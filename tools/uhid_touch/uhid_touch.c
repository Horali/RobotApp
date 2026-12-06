/*
 * uhid_touch.c - Virtual HID Touch Screen daemon over /dev/uhid for Android 13+
 *
 * Creates a BUS_VIRTUAL HID Digitizer touchscreen via /dev/uhid so Android's
 * EventHub classifies it as an internal (IsExternal: false) touchscreen bound
 * to VIEWPORT_INTERNAL with positive deviceId > 0, flags == 0, and genuine
 * InputDispatcher::notifyMotion() delivery.
 *
 * Stdin line protocol (one response line on stdout per command, flushed):
 *   PING                                -> PONG <device_name>
 *   DOWN <x_px> <y_px> <p_0_1> [s_0_1]  -> OK
 *   MOVE <x_px> <y_px> <p_0_1> [s_0_1]  -> OK
 *   UP                                  -> OK
 *   STROKE <n>                          -> followed by <n> lines of:
 *       <dt_ms> <x_px> <y_px> <p_0_1> [s_0_1]
 *                                       -> OK (after executing full stroke)
 *   QUIT                                -> OK (destroys UHID device and exits 0)
 */

#define _GNU_SOURCE

#include <errno.h>
#include <fcntl.h>
#include <linux/hid.h>
#include <linux/input.h>
#include <linux/uhid.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define DEFAULT_WIDTH        1080
#define DEFAULT_HEIGHT       2460
#define DEFAULT_SCALE        10
#define DEFAULT_PRESSURE_MAX 1000
#define DEFAULT_SIZE_MAX     100
#define DEFAULT_WAIT_MS      250
#define DEFAULT_NAME         "touch_hid"
#define MAX_STROKE_SAMPLES   4096
#define LINE_BUF_CAP         16384
#define MAX_LINE_LEN         512

typedef enum {
    MODE_DEFAULT = 0,    /* Touch Screen (0x04) + Finger Physical (0x22) + TipSwitch + InRange + X + Y + TipPressure (7B) */
    MODE_WIDTH,          /* MODE_DEFAULT + Digitizer Width (0x48) (9B) */
    MODE_COMPAT,         /* Touch Screen (0x04) + Finger Physical (0x22) + TipSwitch + X + Y only (5B) */
    MODE_PEN_DIRECT      /* Pen App (0x02, sets INPUT_PROP_DIRECT on 5.x/backport) + Finger Physical (0x22 -> BTN_TOOL_FINGER) + TipSwitch + InRange + X + Y + TipPressure (7B) */
} desc_mode_t;

typedef struct {
    int width;
    int height;
    int scale;
    int pressure_max;
    int size_max;
    int wait_ms;
    uint16_t bus;
    uint32_t vendor;
    uint32_t product;
    uint32_t version;
    desc_mode_t mode;
    char name[128];
    bool dump_desc;
} config_t;

typedef struct {
    double dt_ms;
    double x_px;
    double y_px;
    double pressure;
    double size;
} stroke_sample_t;

typedef struct {
    char buf[LINE_BUF_CAP];
    size_t len;
    bool eof;
} stdin_reader_t;

static volatile sig_atomic_t g_stop = 0;

static void handle_signal(int sig) {
    (void)sig;
    g_stop = 1;
}

static void install_signal_handlers(void) {
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = handle_signal;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0; /* Do NOT set SA_RESTART so poll/read/clock_nanosleep wake immediately */
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGHUP, &sa, NULL);
    sigaction(SIGPIPE, &sa, NULL);
}

static inline bool mode_has_inrange(desc_mode_t m) {
    return m != MODE_COMPAT;
}

static inline bool mode_has_pressure(desc_mode_t m) {
    return m != MODE_COMPAT;
}

static inline bool mode_has_width(desc_mode_t m) {
    return m == MODE_WIDTH;
}

static inline uint8_t mode_app_usage(desc_mode_t m) {
    return (m == MODE_PEN_DIRECT) ? 0x02 : 0x04;
}

static const char *mode_name(desc_mode_t m) {
    switch (m) {
        case MODE_DEFAULT:    return "default";
        case MODE_WIDTH:      return "width";
        case MODE_COMPAT:     return "compat";
        case MODE_PEN_DIRECT: return "pen_direct";
    }
    return "default";
}

typedef struct {
    uint8_t *buf;
    size_t cap;
    size_t len;
    bool overflow;
} desc_writer_t;

static void dw_b1(desc_writer_t *w, uint8_t a) {
    if (w->len + 1 > w->cap) { w->overflow = true; return; }
    w->buf[w->len++] = a;
}

static void dw_b2(desc_writer_t *w, uint8_t a, uint8_t b) {
    if (w->len + 2 > w->cap) { w->overflow = true; return; }
    w->buf[w->len++] = a;
    w->buf[w->len++] = b;
}

/* Emit a 4-byte signed HID global item (e.g. Logical Maximum 0x27) so values >= 32768 never sign-extend negative. */
static void dw_item_s32(desc_writer_t *w, uint8_t tag, int32_t val) {
    if (w->len + 5 > w->cap) { w->overflow = true; return; }
    uint32_t u = (uint32_t)val;
    w->buf[w->len++] = tag;
    w->buf[w->len++] = (uint8_t)(u & 0xFF);
    w->buf[w->len++] = (uint8_t)((u >> 8) & 0xFF);
    w->buf[w->len++] = (uint8_t)((u >> 16) & 0xFF);
    w->buf[w->len++] = (uint8_t)((u >> 24) & 0xFF);
}

static size_t build_hid_descriptor(const config_t *cfg, uint8_t *out, size_t cap) {
    desc_writer_t w = { .buf = out, .cap = cap, .len = 0, .overflow = false };
    int32_t max_x = (int32_t)cfg->width * cfg->scale - 1;
    int32_t max_y = (int32_t)cfg->height * cfg->scale - 1;
    if (max_x < 1) max_x = 1;
    if (max_y < 1) max_y = 1;
    if (max_x > 65535) max_x = 65535;
    if (max_y > 65535) max_y = 65535;

    bool has_inrange = mode_has_inrange(cfg->mode);
    bool has_pressure = mode_has_pressure(cfg->mode);
    bool has_width = mode_has_width(cfg->mode);
    uint8_t n_bits = has_inrange ? 2 : 1;
    uint8_t pad_bits = (uint8_t)(8 - n_bits);

    /* Usage Page (Digitizers), Usage (Touch Screen 0x04 or Pen 0x02), Collection (Application) */
    dw_b2(&w, 0x05, 0x0D);
    dw_b2(&w, 0x09, mode_app_usage(cfg->mode));
    dw_b2(&w, 0xA1, 0x01);

    /* Usage (Finger 0x22), Collection (Physical 0x00) -> sets field->physical = 0x000D0022
     * so Linux hid-input.c maps InRange (0x32) to BTN_TOOL_FINGER instead of BTN_TOOL_PEN. */
    dw_b2(&w, 0x09, 0x22);
    dw_b2(&w, 0xA1, 0x00);

    /* Byte 0: Tip Switch (0x42 -> BTN_TOUCH), optional In Range (0x32 -> BTN_TOOL_FINGER), then padding.
     * TipSwitch MUST precede TipPressure so HID_QUIRK_NOTOUCH is never triggered. */
    dw_b2(&w, 0x09, 0x42);
    if (has_inrange) {
        dw_b2(&w, 0x09, 0x32);
    }
    dw_b2(&w, 0x15, 0x00);     /* Logical Minimum (0) */
    dw_b2(&w, 0x25, 0x01);     /* Logical Maximum (1) */
    dw_b2(&w, 0x75, 0x01);     /* Report Size (1) */
    dw_b2(&w, 0x95, n_bits);   /* Report Count (1 or 2) */
    dw_b2(&w, 0x81, 0x02);     /* Input (Data, Var, Abs) */

    dw_b2(&w, 0x75, 0x01);     /* Report Size (1) */
    dw_b2(&w, 0x95, pad_bits); /* Report Count (6 or 7) */
    dw_b2(&w, 0x81, 0x03);     /* Input (Const, Var, Abs) */

    /* Bytes 1..2: Generic Desktop X (0..max_x) -> ABS_X */
    dw_b2(&w, 0x05, 0x01);         /* Usage Page (Generic Desktop) */
    dw_b2(&w, 0x09, 0x30);         /* Usage (X) */
    dw_b2(&w, 0x15, 0x00);         /* Logical Minimum (0) */
    dw_item_s32(&w, 0x27, max_x);  /* Logical Maximum (max_x) */
    dw_b2(&w, 0x75, 0x10);         /* Report Size (16) */
    dw_b2(&w, 0x95, 0x01);         /* Report Count (1) */
    dw_b2(&w, 0x81, 0x02);         /* Input (Data, Var, Abs) */

    /* Bytes 3..4: Generic Desktop Y (0..max_y) -> ABS_Y */
    dw_b2(&w, 0x09, 0x31);         /* Usage (Y) */
    dw_item_s32(&w, 0x27, max_y);  /* Logical Maximum (max_y) */
    dw_b2(&w, 0x81, 0x02);         /* Input (Data, Var, Abs) */

    /* Bytes 5..6: Digitizer Tip Pressure (0..pressure_max) -> ABS_PRESSURE */
    if (has_pressure) {
        dw_b2(&w, 0x05, 0x0D);                     /* Usage Page (Digitizers) */
        dw_b2(&w, 0x09, 0x30);                     /* Usage (Tip Pressure) */
        dw_b2(&w, 0x15, 0x00);                     /* Logical Minimum (0) */
        dw_item_s32(&w, 0x27, cfg->pressure_max);  /* Logical Maximum (pressure_max) */
        dw_b2(&w, 0x75, 0x10);                     /* Report Size (16) */
        dw_b2(&w, 0x95, 0x01);                     /* Report Count (1) */
        dw_b2(&w, 0x81, 0x02);                     /* Input (Data, Var, Abs) */
    }

    /* Bytes 7..8: Digitizer Width (0x48, 0..size_max) - optional test mode */
    if (has_width) {
        dw_b2(&w, 0x05, 0x0D);                     /* Usage Page (Digitizers) */
        dw_b2(&w, 0x09, 0x48);                     /* Usage (Width) */
        dw_b2(&w, 0x15, 0x00);                     /* Logical Minimum (0) */
        dw_item_s32(&w, 0x27, cfg->size_max);      /* Logical Maximum (size_max) */
        dw_b2(&w, 0x75, 0x10);                     /* Report Size (16) */
        dw_b2(&w, 0x95, 0x01);                     /* Report Count (1) */
        dw_b2(&w, 0x81, 0x02);                     /* Input (Data, Var, Abs) */
    }

    dw_b1(&w, 0xC0); /* End Collection (Physical) */
    dw_b1(&w, 0xC0); /* End Collection (Application) */

    return w.overflow ? 0 : w.len;
}

static int uhid_write_event(int fd, const struct uhid_event *ev) {
    for (;;) {
        ssize_t ret = write(fd, ev, sizeof(*ev));
        if (ret < 0) {
            if (errno == EINTR) {
                if (g_stop) return -1;
                continue;
            }
            if (errno == EAGAIN) {
                struct pollfd pfd = { .fd = fd, .events = POLLOUT };
                poll(&pfd, 1, 50);
                continue;
            }
            return -1;
        }
        if ((size_t)ret != sizeof(*ev)) {
            errno = EIO;
            return -1;
        }
        return 0;
    }
}

static void drain_uhid_events(int fd, bool *saw_start, bool *saw_open) {
    struct uhid_event ev;
    for (;;) {
        memset(&ev, 0, sizeof(ev));
        ssize_t ret = read(fd, &ev, sizeof(ev));
        if (ret < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR) {
                break;
            }
            break;
        }
        if (ret == 0) {
            break;
        }
        switch (ev.type) {
            case UHID_START:
                if (saw_start) *saw_start = true;
                break;
            case UHID_OPEN:
                if (saw_open) *saw_open = true;
                break;
            case UHID_GET_REPORT: {
                struct uhid_event reply;
                memset(&reply, 0, sizeof(reply));
                reply.type = UHID_GET_REPORT_REPLY;
                reply.u.get_report_reply.id = ev.u.get_report.id;
                reply.u.get_report_reply.err = EIO;
                uhid_write_event(fd, &reply);
                break;
            }
            case UHID_SET_REPORT: {
                struct uhid_event reply;
                memset(&reply, 0, sizeof(reply));
                reply.type = UHID_SET_REPORT_REPLY;
                reply.u.set_report_reply.id = ev.u.set_report.id;
                reply.u.set_report_reply.err = EIO;
                uhid_write_event(fd, &reply);
                break;
            }
            default:
                break;
        }
    }
}

static uint16_t clamp_u16_round(double val, int lo, int hi) {
    if (isnan(val) || isinf(val)) val = (double)lo;
    long r = lround(val);
    if (r < lo) r = lo;
    if (r > hi) r = hi;
    return (uint16_t)r;
}

static int emit_touch_report(int fd, const config_t *cfg,
                             bool touching,
                             double x_px, double y_px,
                             double pressure_0_1, double size_0_1) {
    int max_x = cfg->width * cfg->scale - 1;
    int max_y = cfg->height * cfg->scale - 1;
    if (max_x > 65535) max_x = 65535;
    if (max_y > 65535) max_y = 65535;

    uint16_t raw_x = clamp_u16_round(x_px * (double)cfg->scale, 0, max_x);
    uint16_t raw_y = clamp_u16_round(y_px * (double)cfg->scale, 0, max_y);

    /* Android SingleTouchInputMapper treats pressure <= 0 as hovering when ABS_PRESSURE is valid!
     * Always clamp active touches to >= 1 so ACTION_DOWN/MOVE never degrade to ACTION_HOVER_MOVE. */
    uint16_t raw_p = touching
        ? clamp_u16_round(pressure_0_1 * (double)cfg->pressure_max, 1, cfg->pressure_max)
        : 0;
    uint16_t raw_w = touching
        ? clamp_u16_round(size_0_1 * (double)cfg->size_max, 1, cfg->size_max)
        : 0;

    uint8_t report[16];
    size_t pos = 0;

    if (mode_has_inrange(cfg->mode)) {
        report[pos++] = touching ? 0x03 : 0x00; /* bit0=TipSwitch, bit1=InRange */
    } else {
        report[pos++] = touching ? 0x01 : 0x00; /* bit0=TipSwitch */
    }

    report[pos++] = (uint8_t)(raw_x & 0xFF);
    report[pos++] = (uint8_t)((raw_x >> 8) & 0xFF);
    report[pos++] = (uint8_t)(raw_y & 0xFF);
    report[pos++] = (uint8_t)((raw_y >> 8) & 0xFF);

    if (mode_has_pressure(cfg->mode)) {
        report[pos++] = (uint8_t)(raw_p & 0xFF);
        report[pos++] = (uint8_t)((raw_p >> 8) & 0xFF);
    }
    if (mode_has_width(cfg->mode)) {
        report[pos++] = (uint8_t)(raw_w & 0xFF);
        report[pos++] = (uint8_t)((raw_w >> 8) & 0xFF);
    }

    struct uhid_event ev;
    memset(&ev, 0, sizeof(ev));
    ev.type = UHID_INPUT2;
    ev.u.input2.size = (uint16_t)pos;
    memcpy(ev.u.input2.data, report, pos);
    return uhid_write_event(fd, &ev);
}

static void ts_add_ns(struct timespec *ts, int64_t add_ns) {
    if (add_ns <= 0) return;
    int64_t sec = add_ns / 1000000000LL;
    int64_t nsec = add_ns % 1000000000LL;
    ts->tv_sec += sec;
    ts->tv_nsec += nsec;
    if (ts->tv_nsec >= 1000000000L) {
        ts->tv_sec += 1;
        ts->tv_nsec -= 1000000000L;
    }
}

static int sleep_until_monotonic(const struct timespec *target) {
    while (!g_stop) {
        int rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, target, NULL);
        if (rc == 0) return 0;
        if (rc == EINTR) continue;
        return -1;
    }
    return -1;
}

/*
 * Read one '\n'-terminated line from STDIN_FILENO while also polling uhid_fd
 * to drain kernel UHID events. Returns:
 *   1 = line read into out (NUL-terminated, trailing \r\n stripped)
 *   0 = EOF or signal stop
 *  -1 = read error / line too long
 */
static int read_stdin_line(stdin_reader_t *r, int uhid_fd, char *out, size_t out_cap) {
    for (;;) {
        char *nl = memchr(r->buf, '\n', r->len);
        if (nl != NULL) {
            size_t line_len = (size_t)(nl - r->buf);
            size_t copy_len = line_len;
            if (copy_len > 0 && r->buf[copy_len - 1] == '\r') {
                copy_len--;
            }
            if (copy_len >= out_cap) {
                copy_len = out_cap - 1;
            }
            memcpy(out, r->buf, copy_len);
            out[copy_len] = '\0';

            size_t consumed = line_len + 1;
            size_t rem = r->len - consumed;
            if (rem > 0) {
                memmove(r->buf, r->buf + consumed, rem);
            }
            r->len = rem;
            return 1;
        }

        if (r->eof) {
            if (r->len > 0) {
                size_t copy_len = r->len;
                if (copy_len > 0 && r->buf[copy_len - 1] == '\r') copy_len--;
                if (copy_len >= out_cap) copy_len = out_cap - 1;
                memcpy(out, r->buf, copy_len);
                out[copy_len] = '\0';
                r->len = 0;
                return 1;
            }
            return 0;
        }

        if (g_stop) {
            return 0;
        }

        if (r->len >= sizeof(r->buf)) {
            /* Line exceeded internal buffer: discard until newline */
            r->len = 0;
            return -1;
        }

        struct pollfd pfds[2];
        pfds[0].fd = STDIN_FILENO;
        pfds[0].events = POLLIN;
        pfds[0].revents = 0;
        pfds[1].fd = uhid_fd;
        pfds[1].events = POLLIN;
        pfds[1].revents = 0;

        int prc = poll(pfds, 2, -1);
        if (prc < 0) {
            if (errno == EINTR) {
                if (g_stop) return 0;
                continue;
            }
            return -1;
        }

        if (pfds[1].revents & POLLIN) {
            drain_uhid_events(uhid_fd, NULL, NULL);
        }

        if (pfds[0].revents & (POLLIN | POLLHUP | POLLERR)) {
            ssize_t n = read(STDIN_FILENO, r->buf + r->len, sizeof(r->buf) - r->len);
            if (n < 0) {
                if (errno == EINTR) {
                    if (g_stop) return 0;
                    continue;
                }
                return -1;
            }
            if (n == 0) {
                r->eof = true;
            } else {
                r->len += (size_t)n;
            }
        }
    }
}

static void print_usage(const char *prog) {
    fprintf(stderr,
        "Usage: %s [options]\n"
        "  --width <px>          Display width in pixels (default %d)\n"
        "  --height <px>         Display height in pixels (default %d)\n"
        "  --scale <n>           Sub-pixel axis multiplier (default %d -> 0..W*n-1)\n"
        "  --pressure-max <n>    ABS_PRESSURE logical max (default %d)\n"
        "  --size-max <n>        Width axis logical max (default %d)\n"
        "  --name <str>          UHID device name (default \"%s\"; use \"qwerty2\" if 4.19 needs IDC)\n"
        "  --vendor <hex>        HID vendor ID (default 0x0000)\n"
        "  --product <hex>       HID product ID (default 0x0000)\n"
        "  --version <hex>       HID version (default 0x0100)\n"
        "  --bus <hex>           Input bus type (default 0x0006 = BUS_VIRTUAL)\n"
        "  --mode <name>         Descriptor mode: default | width | compat | pen_direct\n"
        "  --wait-ms <ms>        Startup wait for UHID_START/UHID_OPEN (default %d)\n"
        "  --dump-desc           Print HID report descriptor hex bytes and exit\n",
        prog, DEFAULT_WIDTH, DEFAULT_HEIGHT, DEFAULT_SCALE,
        DEFAULT_PRESSURE_MAX, DEFAULT_SIZE_MAX, DEFAULT_NAME, DEFAULT_WAIT_MS);
}

static bool parse_args(int argc, char **argv, config_t *cfg) {
    cfg->width = DEFAULT_WIDTH;
    cfg->height = DEFAULT_HEIGHT;
    cfg->scale = DEFAULT_SCALE;
    cfg->pressure_max = DEFAULT_PRESSURE_MAX;
    cfg->size_max = DEFAULT_SIZE_MAX;
    cfg->wait_ms = DEFAULT_WAIT_MS;
    cfg->bus = BUS_VIRTUAL;
    cfg->vendor = 0x0000;
    cfg->product = 0x0000;
    cfg->version = 0x0100;
    cfg->mode = MODE_DEFAULT;
    cfg->dump_desc = false;
    snprintf(cfg->name, sizeof(cfg->name), "%s", DEFAULT_NAME);

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0) {
            print_usage(argv[0]);
            exit(0);
        } else if (strcmp(argv[i], "--dump-desc") == 0) {
            cfg->dump_desc = true;
        } else if (strcmp(argv[i], "--width") == 0 && i + 1 < argc) {
            cfg->width = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--height") == 0 && i + 1 < argc) {
            cfg->height = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--scale") == 0 && i + 1 < argc) {
            cfg->scale = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--pressure-max") == 0 && i + 1 < argc) {
            cfg->pressure_max = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--size-max") == 0 && i + 1 < argc) {
            cfg->size_max = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--wait-ms") == 0 && i + 1 < argc) {
            cfg->wait_ms = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--name") == 0 && i + 1 < argc) {
            snprintf(cfg->name, sizeof(cfg->name), "%s", argv[++i]);
        } else if (strcmp(argv[i], "--vendor") == 0 && i + 1 < argc) {
            cfg->vendor = (uint32_t)strtoul(argv[++i], NULL, 0);
        } else if (strcmp(argv[i], "--product") == 0 && i + 1 < argc) {
            cfg->product = (uint32_t)strtoul(argv[++i], NULL, 0);
        } else if (strcmp(argv[i], "--version") == 0 && i + 1 < argc) {
            cfg->version = (uint32_t)strtoul(argv[++i], NULL, 0);
        } else if (strcmp(argv[i], "--bus") == 0 && i + 1 < argc) {
            cfg->bus = (uint16_t)strtoul(argv[++i], NULL, 0);
        } else if (strcmp(argv[i], "--mode") == 0 && i + 1 < argc) {
            const char *m = argv[++i];
            if (strcmp(m, "default") == 0) {
                cfg->mode = MODE_DEFAULT;
            } else if (strcmp(m, "width") == 0) {
                cfg->mode = MODE_WIDTH;
            } else if (strcmp(m, "compat") == 0) {
                cfg->mode = MODE_COMPAT;
            } else if (strcmp(m, "pen_direct") == 0) {
                cfg->mode = MODE_PEN_DIRECT;
            } else {
                fprintf(stderr, "uhid_touch: unknown mode '%s'\n", m);
                return false;
            }
        } else {
            fprintf(stderr, "uhid_touch: unknown or incomplete argument '%s'\n", argv[i]);
            return false;
        }
    }

    if (cfg->width <= 0 || cfg->height <= 0 || cfg->scale <= 0) {
        fprintf(stderr, "uhid_touch: width, height, and scale must be > 0\n");
        return false;
    }
    if ((int64_t)cfg->width * cfg->scale > 65536 || (int64_t)cfg->height * cfg->scale > 65536) {
        fprintf(stderr, "uhid_touch: width*scale and height*scale must be <= 65536 (16-bit axis)\n");
        return false;
    }
    if (cfg->pressure_max < 1 || cfg->pressure_max > 65535) {
        fprintf(stderr, "uhid_touch: pressure-max must be in 1..65535\n");
        return false;
    }
    if (cfg->size_max < 1 || cfg->size_max > 65535) {
        fprintf(stderr, "uhid_touch: size-max must be in 1..65535\n");
        return false;
    }
    if (cfg->name[0] == '\0') {
        snprintf(cfg->name, sizeof(cfg->name), "%s", DEFAULT_NAME);
    }
    return true;
}

static void destroy_uhid(int fd, const config_t *cfg, bool *is_down, double last_x, double last_y) {
    if (fd < 0) return;
    if (is_down && *is_down) {
        emit_touch_report(fd, cfg, false, last_x, last_y, 0.0, 0.0);
        *is_down = false;
    }
    struct uhid_event ev;
    memset(&ev, 0, sizeof(ev));
    ev.type = UHID_DESTROY;
    /* Ignore errors during teardown */
    (void)write(fd, &ev, sizeof(ev));
    close(fd);
}

int main(int argc, char **argv) {
    config_t cfg;
    if (!parse_args(argc, argv, &cfg)) {
        print_usage(argv[0]);
        return 2;
    }

    uint8_t rdesc[256];
    size_t rdesc_len = build_hid_descriptor(&cfg, rdesc, sizeof(rdesc));
    if (rdesc_len == 0) {
        fprintf(stderr, "uhid_touch: failed to build HID descriptor\n");
        return 1;
    }

    if (cfg.dump_desc) {
        printf("mode=%s len=%zu max_x=%d max_y=%d\n",
               mode_name(cfg.mode), rdesc_len,
               cfg.width * cfg.scale - 1, cfg.height * cfg.scale - 1);
        for (size_t i = 0; i < rdesc_len; i++) {
            printf("%02x%s", rdesc[i], (i + 1 == rdesc_len) ? "\n" : " ");
        }
        return 0;
    }

    install_signal_handlers();

    int uhid_fd = open("/dev/uhid", O_RDWR | O_CLOEXEC | O_NONBLOCK);
    if (uhid_fd < 0) {
        fprintf(stderr, "uhid_touch: open(/dev/uhid) failed: %s (errno=%d)\n",
                strerror(errno), errno);
        return 1;
    }

    struct uhid_event create_ev;
    memset(&create_ev, 0, sizeof(create_ev));
    create_ev.type = UHID_CREATE2;
    snprintf((char *)create_ev.u.create2.name, sizeof(create_ev.u.create2.name), "%s", cfg.name);
    snprintf((char *)create_ev.u.create2.phys, sizeof(create_ev.u.create2.phys),
             "uhid-touch/%d", (int)getpid());
    create_ev.u.create2.rd_size = (uint16_t)rdesc_len;
    create_ev.u.create2.bus = cfg.bus;
    create_ev.u.create2.vendor = cfg.vendor;
    create_ev.u.create2.product = cfg.product;
    create_ev.u.create2.version = cfg.version;
    create_ev.u.create2.country = 0;
    memcpy(create_ev.u.create2.rd_data, rdesc, rdesc_len);

    if (uhid_write_event(uhid_fd, &create_ev) < 0) {
        fprintf(stderr, "uhid_touch: UHID_CREATE2 failed: %s (errno=%d)\n",
                strerror(errno), errno);
        close(uhid_fd);
        return 1;
    }

    /* Wait briefly for kernel UHID_START and EventHub UHID_OPEN so the device is live before first command. */
    bool saw_start = false;
    bool saw_open = false;
    if (cfg.wait_ms > 0) {
        struct timespec deadline;
        clock_gettime(CLOCK_MONOTONIC, &deadline);
        ts_add_ns(&deadline, (int64_t)cfg.wait_ms * 1000000LL);
        while (!g_stop && !(saw_start && saw_open)) {
            struct timespec now;
            clock_gettime(CLOCK_MONOTONIC, &now);
            int64_t rem_ms = (deadline.tv_sec - now.tv_sec) * 1000LL
                           + (deadline.tv_nsec - now.tv_nsec) / 1000000LL;
            if (rem_ms <= 0) break;
            struct pollfd pfd = { .fd = uhid_fd, .events = POLLIN };
            int prc = poll(&pfd, 1, (int)rem_ms);
            if (prc > 0 && (pfd.revents & POLLIN)) {
                drain_uhid_events(uhid_fd, &saw_start, &saw_open);
            } else if (prc <= 0) {
                break;
            }
        }
    }

    fprintf(stderr,
            "uhid_touch: ready name=\"%s\" mode=%s bus=0x%04x %dx%d scale=%d start=%d open=%d\n",
            cfg.name, mode_name(cfg.mode), cfg.bus,
            cfg.width, cfg.height, cfg.scale,
            saw_start ? 1 : 0, saw_open ? 1 : 0);

    stdin_reader_t reader;
    memset(&reader, 0, sizeof(reader));
    char line[MAX_LINE_LEN];
    bool is_down = false;
    double last_x = 0.0;
    double last_y = 0.0;

    while (!g_stop) {
        int rc = read_stdin_line(&reader, uhid_fd, line, sizeof(line));
        if (rc == 0) {
            break; /* EOF or stop signal */
        }
        if (rc < 0) {
            fprintf(stdout, "ERR line_read_failed\n");
            fflush(stdout);
            continue;
        }

        /* Skip leading whitespace */
        char *p = line;
        while (*p == ' ' || *p == '\t') p++;
        if (*p == '\0') continue;

        if (strcmp(p, "PING") == 0) {
            fprintf(stdout, "PONG %s\n", cfg.name);
            fflush(stdout);
        } else if (strcmp(p, "QUIT") == 0) {
            fprintf(stdout, "OK\n");
            fflush(stdout);
            break;
        } else if (strcmp(p, "UP") == 0) {
            if (emit_touch_report(uhid_fd, &cfg, false, last_x, last_y, 0.0, 0.0) < 0) {
                fprintf(stdout, "ERR uhid_write_failed\n");
            } else {
                is_down = false;
                fprintf(stdout, "OK\n");
            }
            fflush(stdout);
        } else if (strncmp(p, "DOWN ", 5) == 0 || strncmp(p, "MOVE ", 5) == 0) {
            double x = 0.0, y = 0.0, pressure = 0.5, size = 0.3;
            int n = sscanf(p + 5, "%lf %lf %lf %lf", &x, &y, &pressure, &size);
            if (n < 2) {
                fprintf(stdout, "ERR invalid_args\n");
            } else {
                if (n < 3) pressure = 0.5;
                if (n < 4) size = 0.3;
                if (emit_touch_report(uhid_fd, &cfg, true, x, y, pressure, size) < 0) {
                    fprintf(stdout, "ERR uhid_write_failed\n");
                } else {
                    is_down = true;
                    last_x = x;
                    last_y = y;
                    fprintf(stdout, "OK\n");
                }
            }
            fflush(stdout);
        } else if (strncmp(p, "STROKE ", 7) == 0) {
            int count = atoi(p + 7);
            if (count <= 0 || count > MAX_STROKE_SAMPLES) {
                fprintf(stdout, "ERR invalid_stroke_count\n");
                fflush(stdout);
                continue;
            }

            stroke_sample_t *samples = calloc((size_t)count, sizeof(stroke_sample_t));
            if (!samples) {
                fprintf(stdout, "ERR oom\n");
                fflush(stdout);
                continue;
            }

            bool parse_ok = true;
            for (int i = 0; i < count; i++) {
                int lrc = read_stdin_line(&reader, uhid_fd, line, sizeof(line));
                if (lrc <= 0) {
                    parse_ok = false;
                    break;
                }
                if (!parse_ok) {
                    /* Drain remaining sample lines so stdin stays synchronized */
                    continue;
                }
                double dt = 0.0, x = 0.0, y = 0.0, pressure = 0.5, size = 0.3;
                int nf = sscanf(line, "%lf %lf %lf %lf %lf", &dt, &x, &y, &pressure, &size);
                if (nf < 3 || !isfinite(dt) || !isfinite(x) || !isfinite(y)) {
                    parse_ok = false;
                    continue;
                }
                if (nf < 4 || !isfinite(pressure)) pressure = 0.5;
                if (nf < 5 || !isfinite(size)) size = 0.3;
                if (dt < 0.0) dt = 0.0;
                if (dt > 60000.0) dt = 60000.0;
                samples[i].dt_ms = dt;
                samples[i].x_px = x;
                samples[i].y_px = y;
                samples[i].pressure = pressure;
                samples[i].size = size;
            }

            if (!parse_ok) {
                free(samples);
                if (g_stop || reader.eof) break;
                fprintf(stdout, "ERR invalid_stroke_sample\n");
                fflush(stdout);
                continue;
            }

            /* Ensure any stray active touch from a previous DOWN is released first */
            if (is_down) {
                emit_touch_report(uhid_fd, &cfg, false, last_x, last_y, 0.0, 0.0);
                is_down = false;
            }

            struct timespec t_sched;
            clock_gettime(CLOCK_MONOTONIC, &t_sched);

            bool write_ok = true;
            bool released = false;

            for (int i = 0; i < count && !g_stop; i++) {
                if (samples[i].dt_ms > 0.0) {
                    int64_t add_ns = llround(samples[i].dt_ms * 1000000.0);
                    ts_add_ns(&t_sched, add_ns);
                    if (sleep_until_monotonic(&t_sched) < 0) {
                        break;
                    }
                }
                bool is_explicit_release = (i == count - 1 && samples[i].pressure <= 0.0);
                if (is_explicit_release) {
                    if (emit_touch_report(uhid_fd, &cfg, false,
                                          samples[i].x_px, samples[i].y_px, 0.0, 0.0) < 0) {
                        write_ok = false;
                        break;
                    }
                    is_down = false;
                    released = true;
                } else {
                    if (emit_touch_report(uhid_fd, &cfg, true,
                                          samples[i].x_px, samples[i].y_px,
                                          samples[i].pressure, samples[i].size) < 0) {
                        write_ok = false;
                        break;
                    }
                    is_down = true;
                }
                last_x = samples[i].x_px;
                last_y = samples[i].y_px;
            }

            if (write_ok && !released) {
                if (emit_touch_report(uhid_fd, &cfg, false, last_x, last_y, 0.0, 0.0) < 0) {
                    write_ok = false;
                } else {
                    is_down = false;
                }
            }

            free(samples);
            drain_uhid_events(uhid_fd, NULL, NULL);

            if (!g_stop) {
                fprintf(stdout, "%s\n", write_ok ? "OK" : "ERR uhid_write_failed");
                fflush(stdout);
            }
        } else {
            fprintf(stdout, "ERR unknown_command\n");
            fflush(stdout);
        }
    }

    destroy_uhid(uhid_fd, &cfg, &is_down, last_x, last_y);
    return 0;
}
