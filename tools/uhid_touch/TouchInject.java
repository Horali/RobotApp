import android.hardware.input.InputManager;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.InputEvent;
import android.view.MotionEvent;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.PrintStream;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.locks.LockSupport;

/**
 * TouchInject - Fallback touch injection daemon launched via app_process:
 *   CLASSPATH=/data/local/tmp/touch_tools.dex app_process / TouchInject
 *
 * Implements the exact same stdin/stdout line protocol as uhid_touch_arm64 so
 * higher-level drivers can swap between /dev/uhid and InputManager injection
 * transparently.
 *
 * Protocol:
 *   PING                                              -> PONG <name>
 *   DOWN <x> <y> <p> [size [tMaj [tMin [orient]]]]    -> OK
 *   MOVE <x> <y> <p> [size [tMaj [tMin [orient]]]]    -> OK
 *   UP                                                -> OK
 *   STROKE <n>                                        -> <n> lines of:
 *       <dt_ms> <x> <y> <p> [size [tMaj [tMin [orient]]]]
 *                                                     -> OK
 *   QUIT                                              -> OK (exits 0)
 */
public final class TouchInject {
    private static final int INJECT_INPUT_EVENT_MODE_ASYNC = 0;
    private static final int MAX_STROKE_SAMPLES = 4096;

    private final Object inputManager;
    private final Method injectMethod;
    private final Method setDisplayIdMethod;
    private final int displayId;
    private final float sizeToPx;
    private final String name;

    private final MotionEvent.PointerProperties[] pointerProps;
    private final MotionEvent.PointerCoords[] pointerCoords;

    private volatile boolean isDown = false;
    private long downTimeMs = 0L;
    private float lastX = 0f;
    private float lastY = 0f;
    private float lastPressure = 0.5f;
    private float lastSize = 0.3f;
    private float lastTouchMajor = 30f;
    private float lastTouchMinor = 25.5f;
    private float lastOrientation = 0f;

    private static final class Sample {
        double dtMs;
        float x;
        float y;
        float pressure;
        float size;
        float touchMajor;
        float touchMinor;
        float orientation;
    }

    private TouchInject(int displayId, float sizeToPx, String name) throws Exception {
        this.displayId = displayId;
        this.sizeToPx = sizeToPx;
        this.name = name;

        Object mgr = null;
        Method inj = null;

        // Android 14+ moved getInstance()/injectInputEvent() to InputManagerGlobal.
        try {
            Class<?> globalCls = Class.forName("android.hardware.input.InputManagerGlobal");
            Method getInst = globalCls.getMethod("getInstance");
            mgr = getInst.invoke(null);
            inj = globalCls.getMethod("injectInputEvent", InputEvent.class, int.class);
        } catch (Throwable ignored) {
            // Fall through to Android 13 and earlier InputManager.getInstance().
        }

        if (mgr == null || inj == null) {
            Method getInst = InputManager.class.getMethod("getInstance");
            mgr = getInst.invoke(null);
            inj = InputManager.class.getMethod("injectInputEvent", InputEvent.class, int.class);
        }

        if (mgr == null) {
            throw new IllegalStateException("Failed to obtain InputManager instance");
        }

        Method setDisp = null;
        try {
            setDisp = InputEvent.class.getMethod("setDisplayId", int.class);
        } catch (Throwable ignored) {
            // Optional on older API levels.
        }

        this.inputManager = mgr;
        this.injectMethod = inj;
        this.setDisplayIdMethod = setDisp;

        this.pointerProps = new MotionEvent.PointerProperties[] { new MotionEvent.PointerProperties() };
        this.pointerProps[0].id = 0;
        this.pointerProps[0].toolType = MotionEvent.TOOL_TYPE_FINGER;

        this.pointerCoords = new MotionEvent.PointerCoords[] { new MotionEvent.PointerCoords() };
    }

    private static float clamp(float v, float lo, float hi) {
        if (Float.isNaN(v) || Float.isInfinite(v)) return lo;
        if (v < lo) return lo;
        if (v > hi) return hi;
        return v;
    }

    private synchronized boolean injectMotion(
            int action,
            long downTime,
            long eventTime,
            float x,
            float y,
            float pressure,
            float size,
            float touchMajor,
            float touchMinor,
            float orientation) {
        MotionEvent.PointerCoords c = pointerCoords[0];
        c.clear();
        c.x = x;
        c.y = y;
        c.pressure = clamp(pressure, 0.0f, 1.0f);
        c.size = clamp(size, 0.0f, 1.0f);
        c.touchMajor = Math.max(0.0f, touchMajor);
        c.touchMinor = Math.max(0.0f, touchMinor);
        c.toolMajor = c.touchMajor;
        c.toolMinor = c.touchMinor;
        c.orientation = Float.isFinite(orientation) ? orientation : 0.0f;

        MotionEvent ev = MotionEvent.obtain(
                downTime,
                eventTime,
                action,
                1,
                pointerProps,
                pointerCoords,
                0,
                0,
                1.0f,
                1.0f,
                0,
                0,
                InputDevice.SOURCE_TOUCHSCREEN,
                0);
        try {
            if (setDisplayIdMethod != null) {
                try {
                    setDisplayIdMethod.invoke(ev, displayId);
                } catch (Throwable ignored) {
                    // Best effort display binding.
                }
            }
            Object ok = injectMethod.invoke(inputManager, ev, INJECT_INPUT_EVENT_MODE_ASYNC);
            return Boolean.TRUE.equals(ok);
        } catch (Throwable t) {
            System.err.println("TouchInject: injectInputEvent failed: " + t);
            return false;
        } finally {
            ev.recycle();
        }
    }

    private boolean emitDown(float x, float y, float pressure, float size,
                             float touchMajor, float touchMinor, float orientation) {
        long now = SystemClock.uptimeMillis();
        downTimeMs = now;
        lastX = x;
        lastY = y;
        lastPressure = clamp(pressure, 0.01f, 1.0f);
        lastSize = clamp(size, 0.0f, 1.0f);
        lastTouchMajor = touchMajor;
        lastTouchMinor = touchMinor;
        lastOrientation = orientation;
        boolean ok = injectMotion(
                MotionEvent.ACTION_DOWN, downTimeMs, now,
                lastX, lastY, lastPressure, lastSize,
                lastTouchMajor, lastTouchMinor, lastOrientation);
        if (ok) {
            isDown = true;
        }
        return ok;
    }

    private boolean emitMove(float x, float y, float pressure, float size,
                             float touchMajor, float touchMinor, float orientation) {
        if (!isDown) {
            return emitDown(x, y, pressure, size, touchMajor, touchMinor, orientation);
        }
        long now = Math.max(downTimeMs, SystemClock.uptimeMillis());
        lastX = x;
        lastY = y;
        lastPressure = clamp(pressure, 0.01f, 1.0f);
        lastSize = clamp(size, 0.0f, 1.0f);
        lastTouchMajor = touchMajor;
        lastTouchMinor = touchMinor;
        lastOrientation = orientation;
        return injectMotion(
                MotionEvent.ACTION_MOVE, downTimeMs, now,
                lastX, lastY, lastPressure, lastSize,
                lastTouchMajor, lastTouchMinor, lastOrientation);
    }

    private boolean emitUp(float x, float y, float pressure, float size,
                           float touchMajor, float touchMinor, float orientation) {
        long now = Math.max(downTimeMs, SystemClock.uptimeMillis());
        long dt = isDown ? downTimeMs : now;
        lastX = x;
        lastY = y;
        boolean ok = injectMotion(
                MotionEvent.ACTION_UP, dt, now,
                x, y, clamp(pressure, 0.0f, 1.0f), clamp(size, 0.0f, 1.0f),
                touchMajor, touchMinor, orientation);
        isDown = false;
        return ok;
    }

    private void releaseIfDown() {
        if (isDown) {
            emitUp(lastX, lastY, 0.0f, lastSize, lastTouchMajor, lastTouchMinor, lastOrientation);
        }
    }

    private static void sleepUntilNanos(long targetNs) {
        for (;;) {
            long rem = targetNs - System.nanoTime();
            if (rem <= 0L) {
                return;
            }
            if (rem > 2_000_000L) {
                try {
                    Thread.sleep((rem - 1_000_000L) / 1_000_000L);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return;
                }
            } else if (rem > 150_000L) {
                LockSupport.parkNanos(rem - 100_000L);
                if (Thread.interrupted()) {
                    Thread.currentThread().interrupt();
                    return;
                }
            } else {
                // Short spin for sub-millisecond final alignment (API 1 safe).
                Thread.yield();
            }
        }
    }

    private Sample parseSampleTokens(String[] tok, int offset, boolean hasDt) {
        int needed = offset + (hasDt ? 3 : 2);
        if (tok.length < needed) return null;
        try {
            Sample s = new Sample();
            int idx = offset;
            if (hasDt) {
                s.dtMs = Double.parseDouble(tok[idx++]);
                if (!Double.isFinite(s.dtMs) || s.dtMs < 0.0) s.dtMs = 0.0;
                if (s.dtMs > 60000.0) s.dtMs = 60000.0;
            }
            s.x = Float.parseFloat(tok[idx++]);
            s.y = Float.parseFloat(tok[idx++]);
            if (!Float.isFinite(s.x) || !Float.isFinite(s.y)) return null;
            s.pressure = (idx < tok.length) ? Float.parseFloat(tok[idx++]) : 0.5f;
            s.size = (idx < tok.length) ? Float.parseFloat(tok[idx++]) : 0.3f;
            float defaultMajor = clamp(s.size, 0.0f, 1.0f) * sizeToPx;
            s.touchMajor = (idx < tok.length) ? Float.parseFloat(tok[idx++]) : defaultMajor;
            s.touchMinor = (idx < tok.length) ? Float.parseFloat(tok[idx++]) : (s.touchMajor * 0.85f);
            s.orientation = (idx < tok.length) ? Float.parseFloat(tok[idx++]) : 0.0f;
            return s;
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private void runLoop() throws Exception {
        BufferedReader reader = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        PrintStream out = System.out;

        Runtime.getRuntime().addShutdownHook(new Thread(this::releaseIfDown, "TouchInjectCleanup"));
        System.err.println("TouchInject: ready name=\"" + name + "\" display=" + displayId + " sizePx=" + sizeToPx);

        String rawLine;
        while ((rawLine = reader.readLine()) != null) {
            String line = rawLine.trim();
            if (line.isEmpty()) continue;

            if (line.equals("PING")) {
                out.println("PONG " + name);
                out.flush();
                continue;
            }

            if (line.equals("QUIT")) {
                releaseIfDown();
                out.println("OK");
                out.flush();
                return;
            }

            if (line.equals("UP")) {
                boolean ok = emitUp(lastX, lastY, 0.0f, lastSize, lastTouchMajor, lastTouchMinor, lastOrientation);
                out.println(ok ? "OK" : "ERR inject_failed");
                out.flush();
                continue;
            }

            String[] tok = line.split("\\s+");
            String cmd = tok[0];

            if (cmd.equals("DOWN")) {
                Sample s = parseSampleTokens(tok, 1, false);
                if (s == null) {
                    out.println("ERR invalid_args");
                } else {
                    boolean ok = emitDown(s.x, s.y, s.pressure, s.size, s.touchMajor, s.touchMinor, s.orientation);
                    out.println(ok ? "OK" : "ERR inject_failed");
                }
                out.flush();
            } else if (cmd.equals("MOVE")) {
                Sample s = parseSampleTokens(tok, 1, false);
                if (s == null) {
                    out.println("ERR invalid_args");
                } else {
                    boolean ok = emitMove(s.x, s.y, s.pressure, s.size, s.touchMajor, s.touchMinor, s.orientation);
                    out.println(ok ? "OK" : "ERR inject_failed");
                }
                out.flush();
            } else if (cmd.equals("STROKE")) {
                if (tok.length < 2) {
                    out.println("ERR invalid_stroke_count");
                    out.flush();
                    continue;
                }
                int count;
                try {
                    count = Integer.parseInt(tok[1]);
                } catch (NumberFormatException e) {
                    out.println("ERR invalid_stroke_count");
                    out.flush();
                    continue;
                }
                if (count <= 0 || count > MAX_STROKE_SAMPLES) {
                    out.println("ERR invalid_stroke_count");
                    out.flush();
                    continue;
                }

                Sample[] samples = new Sample[count];
                boolean parseOk = true;
                boolean hitEof = false;
                for (int i = 0; i < count; i++) {
                    String sLine = reader.readLine();
                    if (sLine == null) {
                        hitEof = true;
                        parseOk = false;
                        break;
                    }
                    if (!parseOk) {
                        continue; // Drain remaining lines to keep stream in sync.
                    }
                    String trimmed = sLine.trim();
                    Sample s = trimmed.isEmpty() ? null : parseSampleTokens(trimmed.split("\\s+"), 0, true);
                    if (s == null) {
                        parseOk = false;
                    } else {
                        samples[i] = s;
                    }
                }

                if (hitEof) {
                    releaseIfDown();
                    return;
                }
                if (!parseOk) {
                    out.println("ERR invalid_stroke_sample");
                    out.flush();
                    continue;
                }

                releaseIfDown();
                long schedNs = System.nanoTime();
                boolean ok = true;
                boolean released = false;

                for (int i = 0; i < count; i++) {
                    Sample s = samples[i];
                    if (s.dtMs > 0.0) {
                        schedNs += Math.round(s.dtMs * 1_000_000.0);
                        sleepUntilNanos(schedNs);
                    }
                    boolean explicitRelease = (i == count - 1 && s.pressure <= 0.0f);
                    if (i == 0 && !explicitRelease) {
                        ok = emitDown(s.x, s.y, s.pressure, s.size, s.touchMajor, s.touchMinor, s.orientation);
                    } else if (explicitRelease) {
                        ok = emitUp(s.x, s.y, 0.0f, s.size, s.touchMajor, s.touchMinor, s.orientation);
                        released = true;
                    } else {
                        ok = emitMove(s.x, s.y, s.pressure, s.size, s.touchMajor, s.touchMinor, s.orientation);
                    }
                    if (!ok) {
                        break;
                    }
                }

                if (ok && !released) {
                    Sample last = samples[count - 1];
                    ok = emitUp(last.x, last.y, last.pressure, last.size, last.touchMajor, last.touchMinor, last.orientation);
                } else if (!ok) {
                    releaseIfDown();
                }

                out.println(ok ? "OK" : "ERR inject_failed");
                out.flush();
            } else {
                out.println("ERR unknown_command");
                out.flush();
            }
        }

        releaseIfDown();
    }

    public static void main(String[] args) {
        int displayId = 0;
        float sizeToPx = 100.0f;
        String name = "TouchInject";

        for (int i = 0; i < args.length; i++) {
            if ("--display".equals(args[i]) && i + 1 < args.length) {
                displayId = Integer.parseInt(args[++i]);
            } else if ("--size-px".equals(args[i]) && i + 1 < args.length) {
                sizeToPx = Float.parseFloat(args[++i]);
            } else if ("--name".equals(args[i]) && i + 1 < args.length) {
                name = args[++i];
            } else if ("--help".equals(args[i]) || "-h".equals(args[i])) {
                System.err.println("Usage: CLASSPATH=/data/local/tmp/touch_tools.dex app_process / TouchInject [--display 0] [--size-px 100] [--name TouchInject]");
                return;
            }
        }

        try {
            TouchInject daemon = new TouchInject(displayId, sizeToPx, name);
            daemon.runLoop();
        } catch (Throwable t) {
            System.err.println("TouchInject: fatal error: " + t);
            t.printStackTrace(System.err);
            System.exit(1);
        }
    }
}
