package com.robotapp.motionprobe;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Rect;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.hardware.input.InputManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.Gravity;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.view.VerifiedInputEvent;
import android.view.VerifiedMotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStreamWriter;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * Full-screen probe Activity that captures every MotionEvent (plus all batched
 * historical samples) and logs JSONL to both:
 *   - /sdcard/Android/data/com.robotapp.motionprobe/files/events.jsonl
 *   - Logcat tag "MotionProbe" (adb logcat -d -s MotionProbe:I)
 *
 * Modes:
 *   - Default (probe mode): blank capture canvas; consumes all touches cleanly.
 *   - Human Feed Mode (--ez feed_mode true [--ei duration_sec 300]):
 *     Interactive vertical social-feed mockup with Like/Save/Comment/Share buttons,
 *     live countdown timer, swipe/tap counters, DONE button, and touch-gated
 *     accelerometer/gyroscope logging for realistic human touch capture.
 */
public final class MotionProbeActivity extends Activity implements SensorEventListener {
    private static final String TAG = "MotionProbe";
    private static final String LOG_FILE_NAME = "events.jsonl";

    private InputManager inputManager;
    private AccessibilityManager accessibilityManager;
    private SensorManager sensorManager;
    private Sensor accelSensor;
    private Sensor gyroSensor;

    private FrameLayout rootLayout;
    private TextView statusView;
    private TextView hudTimerView;
    private TextView hudBannerView;
    private View hudBar;
    private BufferedWriter fileWriter;
    private File logFile;
    private long seq = 0L;

    private boolean feedMode = false;
    private int durationSec = 300;
    private long sessionStartMs = 0L;
    private boolean sessionEnded = false;
    private int swipeCount = 0;
    private int tapCount = 0;
    private float strokeStartX = 0f;
    private float strokeStartY = 0f;
    private boolean fingerDown = false;
    private long lastTouchWallMs = 0L;

    private final Handler uiHandler = new Handler(Looper.getMainLooper());
    private final Runnable timerTick = new Runnable() {
        @Override
        public void run() {
            if (!feedMode || sessionEnded) return;
            long elapsedSec = (System.currentTimeMillis() - sessionStartMs) / 1000L;
            long rem = Math.max(0L, durationSec - elapsedSec);
            updateFeedHud(rem);
            if (rem <= 0L) {
                finishHumanSession("timer");
            } else {
                uiHandler.postDelayed(this, 500L);
            }
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        if (Build.VERSION.SDK_INT >= 28) {
            WindowManager.LayoutParams lp = getWindow().getAttributes();
            lp.layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
            getWindow().setAttributes(lp);
        }

        inputManager = (InputManager) getSystemService(Context.INPUT_SERVICE);
        accessibilityManager = (AccessibilityManager) getSystemService(Context.ACCESSIBILITY_SERVICE);
        sensorManager = (SensorManager) getSystemService(Context.SENSOR_SERVICE);
        if (sensorManager != null) {
            accelSensor = sensorManager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER);
            gyroSensor = sensorManager.getDefaultSensor(Sensor.TYPE_GYROSCOPE);
        }

        Intent intent = getIntent();
        feedMode = intent != null && intent.getBooleanExtra("feed_mode", false);
        durationSec = intent != null ? intent.getIntExtra("duration_sec", 300) : 300;
        if (durationSec < 10) durationSec = 10;
        boolean clear = intent != null && intent.getBooleanExtra("clear", feedMode);

        buildUi();
        openLogFile(clear);
        emitSnapshot();

        if (feedMode) {
            startHumanSession();
        } else {
            updateOverlay("MotionProbe ready\nFile: " + (logFile != null ? logFile.getAbsolutePath() : "<none>"));
        }
    }

    private void buildUi() {
        rootLayout = new FrameLayout(this);
        rootLayout.setBackgroundColor(Color.parseColor("#0D1117"));

        if (feedMode) {
            buildFeedModeUi(rootLayout);
        } else {
            statusView = new TextView(this);
            statusView.setTextColor(Color.parseColor("#E6EDF3"));
            statusView.setTextSize(13f);
            statusView.setTypeface(Typeface.MONOSPACE);
            statusView.setPadding(36, 96, 36, 36);
            statusView.setGravity(Gravity.TOP | Gravity.START);
            rootLayout.addView(statusView, new FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.MATCH_PARENT,
                    FrameLayout.LayoutParams.MATCH_PARENT));
        }

        setContentView(rootLayout);

        // Exclude left/right screen edges from Android back-gesture interception so full strokes arrive.
        if (Build.VERSION.SDK_INT >= 29) {
            rootLayout.post(() -> {
                int w = rootLayout.getWidth();
                int h = rootLayout.getHeight();
                if (w > 0 && h > 0) {
                    List<Rect> rects = new ArrayList<>();
                    int strip = Math.min(80, w / 8);
                    rects.add(new Rect(0, h / 6, strip, h - h / 8));
                    rects.add(new Rect(w - strip, h / 6, w, h - h / 8));
                    rootLayout.setSystemGestureExclusionRects(rects);
                }
            });
        }
    }

    private void buildFeedModeUi(FrameLayout root) {
        DisplayMetrics dm = getResources().getDisplayMetrics();
        int screenH = dm.heightPixels > 0 ? dm.heightPixels : 2460;
        int cardH = Math.max(900, (int) (screenH * 0.68f));

        ScrollView scrollView = new ScrollView(this);
        scrollView.setFillViewport(true);
        scrollView.setVerticalScrollBarEnabled(false);

        LinearLayout feedList = new LinearLayout(this);
        feedList.setOrientation(LinearLayout.VERTICAL);
        feedList.setPadding(24, 190, 24, 160);

        String[] creators = new String[] {
                "@drift_lab", "@street_ramen", "@pixel_craft", "@night_drives",
                "@tiny_kitchen", "@retro_arcade", "@cloud_sketches", "@espresso_shots",
                "@synth_loops", "@urban_lens", "@cat_chronicles", "@mini_builds"
        };
        String[] captions = new String[] {
                "Scroll naturally like your normal Shorts / Reels feed.",
                "Mix fast flicks, slower reads, short scroll-backs, and taps.",
                "Tap LIKE, SAVE, or COMMENT whenever it feels natural.",
                "Hold the phone in your normal hand position.",
                "Try a few shorter swipes and a few longer full-screen swipes.",
                "Pause for 1-3 seconds on clips you like, then flick up.",
                "Occasionally scroll back up one card to re-read.",
                "Tap the top search pill or card buttons at your own pace."
        };
        int[][] palettes = new int[][] {
                { Color.parseColor("#1B2838"), Color.parseColor("#2A475E") },
                { Color.parseColor("#2B193D"), Color.parseColor("#442B48") },
                { Color.parseColor("#16302B"), Color.parseColor("#26534C") },
                { Color.parseColor("#3B1F2B"), Color.parseColor("#6B2D3D") },
                { Color.parseColor("#1E293B"), Color.parseColor("#334155") },
                { Color.parseColor("#2E2318"), Color.parseColor("#543D28") }
        };

        // Fake search pill at top of feed to encourage occasional upper-screen taps
        TextView searchPill = new TextView(this);
        searchPill.setText("Search clips, creators, tags...");
        searchPill.setTextColor(Color.parseColor("#9CA3AF"));
        searchPill.setTextSize(15f);
        searchPill.setPadding(40, 28, 40, 28);
        GradientDrawable pillBg = new GradientDrawable();
        pillBg.setColor(Color.parseColor("#1F2937"));
        pillBg.setCornerRadius(48f);
        searchPill.setBackground(pillBg);
        LinearLayout.LayoutParams pillLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        pillLp.bottomMargin = 28;
        searchPill.setOnClickListener(v -> searchPill.setText("Trending: gaming, food, music, edits"));
        feedList.addView(searchPill, pillLp);

        for (int i = 0; i < 60; i++) {
            int[] pal = palettes[i % palettes.length];
            GradientDrawable cardBg = new GradientDrawable(
                    GradientDrawable.Orientation.TOP_BOTTOM, pal);
            cardBg.setCornerRadius(36f);

            LinearLayout card = new LinearLayout(this);
            card.setOrientation(LinearLayout.VERTICAL);
            card.setBackground(cardBg);
            card.setPadding(40, 44, 40, 36);
            card.setMinimumHeight(cardH);

            TextView badge = new TextView(this);
            badge.setText(String.format(Locale.US, "CLIP #%02d  •  %s", i + 1, creators[i % creators.length]));
            badge.setTextColor(Color.parseColor("#E5E7EB"));
            badge.setTextSize(16f);
            badge.setTypeface(Typeface.DEFAULT_BOLD);
            card.addView(badge);

            TextView body = new TextView(this);
            body.setText(captions[i % captions.length]);
            body.setTextColor(Color.parseColor("#D1D5DB"));
            body.setTextSize(18f);
            body.setPadding(0, 36, 0, 36);
            LinearLayout.LayoutParams bodyLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f);
            card.addView(body, bodyLp);

            LinearLayout actionsRow = new LinearLayout(this);
            actionsRow.setOrientation(LinearLayout.HORIZONTAL);
            actionsRow.setGravity(Gravity.CENTER_VERTICAL);

            final int baseLikes = 120 + (i * 37) % 850;
            final boolean[] liked = { false };
            final boolean[] saved = { false };

            Button likeBtn = makeActionChip("LIKE " + baseLikes);
            likeBtn.setOnClickListener(v -> {
                liked[0] = !liked[0];
                likeBtn.setText(liked[0] ? ("LIKED " + (baseLikes + 1)) : ("LIKE " + baseLikes));
                likeBtn.setTextColor(liked[0] ? Color.parseColor("#FF5C8A") : Color.parseColor("#F3F4F6"));
            });

            Button saveBtn = makeActionChip("SAVE");
            saveBtn.setOnClickListener(v -> {
                saved[0] = !saved[0];
                saveBtn.setText(saved[0] ? "SAVED" : "SAVE");
                saveBtn.setTextColor(saved[0] ? Color.parseColor("#60A5FA") : Color.parseColor("#F3F4F6"));
            });

            Button commentBtn = makeActionChip("COMMENT");
            commentBtn.setOnClickListener(v -> commentBtn.setText("COMMENTS (" + (4 + (baseLikes % 19)) + ")"));

            LinearLayout.LayoutParams chipLp = new LinearLayout.LayoutParams(
                    0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
            chipLp.setMargins(8, 0, 8, 0);
            actionsRow.addView(likeBtn, chipLp);
            actionsRow.addView(saveBtn, chipLp);
            actionsRow.addView(commentBtn, chipLp);
            card.addView(actionsRow);

            LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            cardLp.bottomMargin = 32;
            feedList.addView(card, cardLp);
        }

        scrollView.addView(feedList);
        root.addView(scrollView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT));

        // Floating top recording HUD bar
        LinearLayout hud = new LinearLayout(this);
        hud.setOrientation(LinearLayout.HORIZONTAL);
        hud.setGravity(Gravity.CENTER_VERTICAL);
        hud.setBackgroundColor(Color.parseColor("#E6111827"));
        hud.setPadding(32, 72, 24, 24);
        hudBar = hud;

        hudTimerView = new TextView(this);
        hudTimerView.setTextColor(Color.parseColor("#F9FAFB"));
        hudTimerView.setTextSize(14f);
        hudTimerView.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        LinearLayout.LayoutParams timerLp = new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        hud.addView(hudTimerView, timerLp);

        Button doneBtn = new Button(this);
        doneBtn.setText("DONE");
        doneBtn.setTextColor(Color.WHITE);
        doneBtn.setTextSize(13f);
        GradientDrawable doneBg = new GradientDrawable();
        doneBg.setColor(Color.parseColor("#16A34A"));
        doneBg.setCornerRadius(20f);
        doneBtn.setBackground(doneBg);
        doneBtn.setPadding(32, 12, 32, 12);
        doneBtn.setOnClickListener(v -> finishHumanSession("done_button"));
        hud.addView(doneBtn);

        root.addView(hud, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.TOP));

        hudBannerView = new TextView(this);
        hudBannerView.setVisibility(View.GONE);
        hudBannerView.setBackgroundColor(Color.parseColor("#EE14532D"));
        hudBannerView.setTextColor(Color.WHITE);
        hudBannerView.setTextSize(18f);
        hudBannerView.setTypeface(Typeface.DEFAULT_BOLD);
        hudBannerView.setGravity(Gravity.CENTER);
        hudBannerView.setPadding(48, 48, 48, 48);
        root.addView(hudBannerView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.CENTER));
    }

    private Button makeActionChip(String label) {
        Button b = new Button(this);
        b.setText(label);
        b.setTextColor(Color.parseColor("#F3F4F6"));
        b.setTextSize(13f);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.parseColor("#55000000"));
        bg.setCornerRadius(24f);
        b.setBackground(bg);
        b.setPadding(16, 16, 16, 16);
        return b;
    }

    private void startHumanSession() {
        sessionStartMs = System.currentTimeMillis();
        sessionEnded = false;
        swipeCount = 0;
        tapCount = 0;
        updateFeedHud(durationSec);
        registerSensors();
        uiHandler.removeCallbacks(timerTick);
        uiHandler.postDelayed(timerTick, 500L);
    }

    private void updateFeedHud(long remSec) {
        if (hudTimerView == null) return;
        long mm = remSec / 60L;
        long ss = remSec % 60L;
        hudTimerView.setText(String.format(Locale.US,
                "REC %02d:%02d  |  Swipes: %d  Taps: %d", mm, ss, swipeCount, tapCount));
    }

    private void finishHumanSession(String reason) {
        if (sessionEnded) return;
        sessionEnded = true;
        uiHandler.removeCallbacks(timerTick);
        unregisterSensors();
        try {
            JSONObject obj = new JSONObject();
            obj.put("type", "session_end");
            obj.put("wallMs", System.currentTimeMillis());
            obj.put("elapsedSec", (System.currentTimeMillis() - sessionStartMs) / 1000.0);
            obj.put("swipes", swipeCount);
            obj.put("taps", tapCount);
            obj.put("reason", reason);
            writeJsonLine(obj);
        } catch (JSONException e) {
            Log.e(TAG, "session_end JSON error: " + e.getMessage());
        }
        if (hudBannerView != null) {
            hudBannerView.setText(String.format(Locale.US,
                    "Recording Saved!\nSwipes: %d  |  Taps: %d\nYou can put the phone down.",
                    swipeCount, tapCount));
            hudBannerView.setVisibility(View.VISIBLE);
        }
    }

    private void registerSensors() {
        if (!feedMode || sensorManager == null) return;
        if (accelSensor != null) {
            sensorManager.registerListener(this, accelSensor, SensorManager.SENSOR_DELAY_GAME);
        }
        if (gyroSensor != null) {
            sensorManager.registerListener(this, gyroSensor, SensorManager.SENSOR_DELAY_GAME);
        }
    }

    private void unregisterSensors() {
        if (sensorManager != null) {
            sensorManager.unregisterListener(this);
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (feedMode && !sessionEnded) {
            registerSensors();
        }
    }

    @Override
    protected void onPause() {
        unregisterSensors();
        super.onPause();
    }

    @Override
    public void onSensorChanged(SensorEvent event) {
        if (!feedMode || sessionEnded) return;
        long now = System.currentTimeMillis();
        if (!fingerDown && (now - lastTouchWallMs) > 250L) {
            return;
        }
        String kind = (event.sensor.getType() == Sensor.TYPE_ACCELEROMETER) ? "accel" : "gyro";
        try {
            JSONObject obj = new JSONObject();
            obj.put("type", "sensor");
            obj.put("sensor", kind);
            obj.put("wallMs", now);
            obj.put("eventTimeNs", event.timestamp);
            obj.put("x", round6(event.values[0]));
            obj.put("y", round6(event.values[1]));
            obj.put("z", round6(event.values[2]));
            writeJsonLine(obj);
        } catch (JSONException ignored) {
            // Skip malformed sensor sample.
        }
    }

    @Override
    public void onAccuracyChanged(Sensor sensor, int accuracy) {
        // Unused.
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        boolean nextFeed = intent != null && intent.getBooleanExtra("feed_mode", false);
        if (nextFeed != feedMode) {
            feedMode = nextFeed;
            durationSec = intent != null ? intent.getIntExtra("duration_sec", 300) : 300;
            buildUi();
        }
        if (intent != null && intent.getBooleanExtra("clear", false)) {
            seq = 0L;
            openLogFile(true);
            emitSnapshot();
            if (feedMode) {
                startHumanSession();
            } else {
                updateOverlay("MotionProbe cleared\nFile: " + (logFile != null ? logFile.getAbsolutePath() : "<none>"));
            }
        }
    }

    @Override
    protected void onDestroy() {
        uiHandler.removeCallbacks(timerTick);
        unregisterSensors();
        closeLogFile();
        super.onDestroy();
    }

    private void openLogFile(boolean truncate) {
        closeLogFile();
        File dir = getExternalFilesDir(null);
        if (dir == null) {
            dir = getFilesDir();
        }
        if (dir != null && !dir.exists()) {
            dir.mkdirs();
        }
        logFile = new File(dir, LOG_FILE_NAME);
        try {
            FileOutputStream fos = new FileOutputStream(logFile, !truncate);
            fileWriter = new BufferedWriter(new OutputStreamWriter(fos, StandardCharsets.UTF_8));
        } catch (IOException e) {
            Log.e(TAG, "Failed to open events.jsonl: " + e.getMessage());
            fileWriter = null;
        }
    }

    private void closeLogFile() {
        if (fileWriter != null) {
            try {
                fileWriter.flush();
                fileWriter.close();
            } catch (IOException ignored) {
                // Ignore teardown IO errors.
            }
            fileWriter = null;
        }
    }

    private synchronized void writeJsonLine(JSONObject obj) {
        String line = obj.toString();
        if (!feedMode || !"sensor".equals(obj.optString("type"))) {
            Log.i(TAG, line);
        }
        if (fileWriter != null) {
            try {
                fileWriter.write(line);
                fileWriter.newLine();
                fileWriter.flush();
            } catch (IOException e) {
                Log.e(TAG, "Failed writing events.jsonl: " + e.getMessage());
            }
        }
    }

    private void updateOverlay(String text) {
        if (statusView != null) {
            statusView.setText(text);
        }
    }

    private void emitSnapshot() {
        try {
            JSONObject obj = new JSONObject();
            obj.put("type", "snapshot");
            obj.put("wallMs", System.currentTimeMillis());
            obj.put("sdkInt", Build.VERSION.SDK_INT);
            obj.put("feedMode", feedMode);

            DisplayMetrics dm = new DisplayMetrics();
            getWindowManager().getDefaultDisplay().getRealMetrics(dm);
            obj.put("displayWidthPx", dm.widthPixels);
            obj.put("displayHeightPx", dm.heightPixels);
            obj.put("densityDpi", dm.densityDpi);

            JSONArray devs = new JSONArray();
            if (inputManager != null) {
                int[] ids = inputManager.getInputDeviceIds();
                if (ids != null) {
                    for (int id : ids) {
                        InputDevice dev = inputManager.getInputDevice(id);
                        if (dev != null) {
                            devs.put(serializeInputDevice(dev));
                        }
                    }
                }
            }
            obj.put("inputDevices", devs);
            obj.put("accessibility", serializeAccessibility());
            writeJsonLine(obj);
        } catch (JSONException e) {
            Log.e(TAG, "Snapshot JSON error: " + e.getMessage());
        }
    }

    @Override
    public boolean dispatchTouchEvent(MotionEvent ev) {
        boolean isHudTouch = false;
        if (feedMode && hudBar != null && ev.getRawY() <= hudBar.getBottom()) {
            isHudTouch = true;
        }
        if (!feedMode || !sessionEnded) {
            recordMotionEvent(ev, "touch", isHudTouch);
        }
        if (feedMode) {
            return super.dispatchTouchEvent(ev);
        }
        return true;
    }

    @Override
    public boolean dispatchGenericMotionEvent(MotionEvent ev) {
        recordMotionEvent(ev, "generic", false);
        return !feedMode || super.dispatchGenericMotionEvent(ev);
    }

    private void recordMotionEvent(MotionEvent ev, String channel, boolean isHudTouch) {
        long currentSeq = ++seq;
        int action = ev.getAction();
        int actionMasked = ev.getActionMasked();
        int historySize = ev.getHistorySize();
        int pointerCount = ev.getPointerCount();
        int pointerId = pointerCount > 0 ? ev.getPointerId(0) : -1;
        int toolType = pointerCount > 0 ? ev.getToolType(0) : MotionEvent.TOOL_TYPE_UNKNOWN;
        int deviceId = ev.getDeviceId();
        int source = ev.getSource();
        int flags = ev.getFlags();

        lastTouchWallMs = System.currentTimeMillis();
        if (actionMasked == MotionEvent.ACTION_DOWN) {
            fingerDown = true;
            strokeStartX = ev.getRawX();
            strokeStartY = ev.getRawY();
        } else if (actionMasked == MotionEvent.ACTION_UP || actionMasked == MotionEvent.ACTION_CANCEL) {
            fingerDown = false;
            if (feedMode && !isHudTouch && actionMasked == MotionEvent.ACTION_UP) {
                double dist = Math.hypot(ev.getRawX() - strokeStartX, ev.getRawY() - strokeStartY);
                if (dist >= 80.0) {
                    swipeCount++;
                } else {
                    tapCount++;
                }
                long rem = Math.max(0L, durationSec - (System.currentTimeMillis() - sessionStartMs) / 1000L);
                updateFeedHud(rem);
            }
        }

        try {
            JSONObject obj = new JSONObject();
            obj.put("type", "motion");
            obj.put("channel", channel);
            if (isHudTouch) {
                obj.put("hudTouch", true);
            }
            obj.put("seq", currentSeq);
            obj.put("wallMs", lastTouchWallMs);

            obj.put("action", action);
            obj.put("actionMasked", actionMasked);
            obj.put("actionName", MotionEvent.actionToString(action));

            obj.put("deviceId", deviceId);
            obj.put("source", source);
            obj.put("sourceHex", String.format(Locale.US, "0x%08x", source));
            obj.put("flags", flags);
            obj.put("flagsHex", String.format(Locale.US, "0x%08x", flags));
            obj.put("toolType", toolType);
            obj.put("toolTypeName", toolTypeToString(toolType));

            obj.put("pointerCount", pointerCount);
            obj.put("pointerId", pointerId);

            obj.put("x", round6(ev.getX()));
            obj.put("y", round6(ev.getY()));
            obj.put("rawX", round6(ev.getRawX()));
            obj.put("rawY", round6(ev.getRawY()));
            obj.put("pressure", round6(ev.getPressure()));
            obj.put("size", round6(ev.getSize()));
            obj.put("touchMajor", round6(ev.getTouchMajor()));
            obj.put("touchMinor", round6(ev.getTouchMinor()));
            obj.put("toolMajor", round6(ev.getToolMajor()));
            obj.put("toolMinor", round6(ev.getToolMinor()));
            obj.put("orientation", round6(ev.getOrientation()));
            obj.put("xPrecision", round6(ev.getXPrecision()));
            obj.put("yPrecision", round6(ev.getYPrecision()));
            obj.put("downTime", ev.getDownTime());
            obj.put("eventTime", ev.getEventTime());
            obj.put("historySize", historySize);

            JSONArray history = new JSONArray();
            for (int h = 0; h < historySize; h++) {
                JSONObject hs = new JSONObject();
                hs.put("idx", h);
                hs.put("eventTime", ev.getHistoricalEventTime(h));
                hs.put("x", round6(ev.getHistoricalX(0, h)));
                hs.put("y", round6(ev.getHistoricalY(0, h)));
                hs.put("pressure", round6(ev.getHistoricalPressure(0, h)));
                hs.put("size", round6(ev.getHistoricalSize(0, h)));
                hs.put("touchMajor", round6(ev.getHistoricalTouchMajor(0, h)));
                hs.put("touchMinor", round6(ev.getHistoricalTouchMinor(0, h)));
                hs.put("toolMajor", round6(ev.getHistoricalToolMajor(0, h)));
                hs.put("toolMinor", round6(ev.getHistoricalToolMinor(0, h)));
                hs.put("orientation", round6(ev.getHistoricalOrientation(0, h)));
                history.put(hs);
            }
            obj.put("history", history);

            boolean isBoundary = (actionMasked == MotionEvent.ACTION_DOWN
                    || actionMasked == MotionEvent.ACTION_UP
                    || actionMasked == MotionEvent.ACTION_CANCEL);

            JSONObject verifyObj = null;
            JSONObject a11yObj = null;
            if (isBoundary) {
                InputDevice dev = InputDevice.getDevice(deviceId);
                obj.put("inputDevice", dev != null ? serializeInputDevice(dev) : JSONObject.NULL);
                verifyObj = serializeVerification(ev);
                obj.put("verification", verifyObj);
                a11yObj = serializeAccessibility();
                obj.put("accessibility", a11yObj);
            }

            writeJsonLine(obj);

            if (!feedMode && (isBoundary || (currentSeq % 5 == 0))) {
                String verifySummary = (verifyObj != null)
                        ? ("verified=" + verifyObj.optBoolean("verified")
                           + " vDevId=" + verifyObj.optInt("verifiedDeviceId", -999)
                           + " vFlags=0x" + Integer.toHexString(verifyObj.optInt("verifiedFlags", 0)))
                        : "(move)";
                String a11ySummary = (a11yObj != null)
                        ? ("a11yEnabled=" + a11yObj.optBoolean("isEnabled")
                           + " services=" + a11yObj.optInt("enabledServicesCount"))
                        : "";
                updateOverlay(String.format(Locale.US,
                        "MotionProbe seq=%d [%s/%s]\n"
                        + "deviceId=%d source=0x%x flags=0x%x tool=%s\n"
                        + "pos=(%.2f, %.2f) raw=(%.2f, %.2f)\n"
                        + "pressure=%.4f size=%.4f\n"
                        + "touchMaj=%.2f touchMin=%.2f hist=%d\n"
                        + "%s\n%s",
                        currentSeq, channel, MotionEvent.actionToString(action),
                        deviceId, source, flags, toolTypeToString(toolType),
                        ev.getX(), ev.getY(), ev.getRawX(), ev.getRawY(),
                        ev.getPressure(), ev.getSize(),
                        ev.getTouchMajor(), ev.getTouchMinor(), historySize,
                        verifySummary, a11ySummary));
            }
        } catch (JSONException e) {
            Log.e(TAG, "Event JSON error: " + e.getMessage());
        }
    }

    private JSONObject serializeInputDevice(InputDevice dev) throws JSONException {
        JSONObject d = new JSONObject();
        d.put("id", dev.getId());
        d.put("name", dev.getName());
        d.put("descriptor", dev.getDescriptor());
        d.put("isVirtual", dev.isVirtual());
        d.put("isExternal", getIsExternal(dev));
        d.put("sources", dev.getSources());
        d.put("sourcesHex", String.format(Locale.US, "0x%08x", dev.getSources()));
        d.put("keyboardType", dev.getKeyboardType());
        d.put("vendorId", dev.getVendorId());
        d.put("productId", dev.getProductId());

        JSONArray ranges = new JSONArray();
        List<InputDevice.MotionRange> list = dev.getMotionRanges();
        if (list != null) {
            for (InputDevice.MotionRange r : list) {
                JSONObject ro = new JSONObject();
                ro.put("axis", r.getAxis());
                ro.put("axisName", MotionEvent.axisToString(r.getAxis()));
                ro.put("source", r.getSource());
                ro.put("min", round6(r.getMin()));
                ro.put("max", round6(r.getMax()));
                ro.put("flat", round6(r.getFlat()));
                ro.put("fuzz", round6(r.getFuzz()));
                ro.put("resolution", round6(r.getResolution()));
                ranges.put(ro);
            }
        }
        d.put("motionRanges", ranges);
        return d;
    }

    private static boolean getIsExternal(InputDevice dev) {
        if (Build.VERSION.SDK_INT >= 29) {
            return dev.isExternal();
        }
        try {
            Method m = InputDevice.class.getMethod("isExternal");
            Object v = m.invoke(dev);
            return Boolean.TRUE.equals(v);
        } catch (Throwable ignored) {
            return false;
        }
    }

    private JSONObject serializeVerification(MotionEvent ev) throws JSONException {
        JSONObject v = new JSONObject();
        if (Build.VERSION.SDK_INT < 30 || inputManager == null) {
            v.put("verified", false);
            v.put("unsupported", true);
            return v;
        }

        VerifiedInputEvent verified = null;
        try {
            verified = inputManager.verifyInputEvent(ev);
        } catch (Throwable t) {
            v.put("verified", false);
            v.put("error", t.toString());
            return v;
        }

        if (verified == null) {
            v.put("verified", false);
            v.put("verifiedDeviceId", JSONObject.NULL);
            v.put("verifiedFlags", JSONObject.NULL);
            return v;
        }

        v.put("verified", true);
        v.put("verifiedDeviceId", verified.getDeviceId());
        v.put("verifiedSource", verified.getSource());
        v.put("verifiedDisplayId", verified.getDisplayId());
        v.put("verifiedEventTimeNanos", verified.getEventTimeNanos());

        if (verified instanceof VerifiedMotionEvent) {
            VerifiedMotionEvent vm = (VerifiedMotionEvent) verified;
            int vFlags = readVerifiedFlags(vm);
            v.put("verifiedFlags", vFlags);
            v.put("verifiedFlagsHex", String.format(Locale.US, "0x%08x", vFlags));
            v.put("verifiedActionMasked", vm.getActionMasked());
            v.put("verifiedRawX", round6(vm.getRawX()));
            v.put("verifiedRawY", round6(vm.getRawY()));
            v.put("verifiedDownTimeNanos", vm.getDownTimeNanos());
            v.put("verifiedMetaState", vm.getMetaState());
            v.put("verifiedButtonState", vm.getButtonState());
        } else {
            v.put("verifiedFlags", JSONObject.NULL);
        }
        return v;
    }

    private static int readVerifiedFlags(VerifiedMotionEvent vm) {
        try {
            Method m = VerifiedMotionEvent.class.getMethod("getFlags");
            Object res = m.invoke(vm);
            if (res instanceof Integer) {
                return (Integer) res;
            }
        } catch (Throwable ignored) {
            // Fall back to public getFlag(int) probing for known flags.
        }
        int mask = 0;
        int[] knownFlags = new int[] {
                MotionEvent.FLAG_WINDOW_IS_OBSCURED,
                MotionEvent.FLAG_WINDOW_IS_PARTIALLY_OBSCURED,
                0x8,          // FLAG_IS_GENERATED_GESTURE
                0x800,        // FLAG_IS_ACCESSIBILITY_EVENT
                0x80000000    // FLAG_TAINTED
        };
        for (int f : knownFlags) {
            try {
                Boolean b = vm.getFlag(f);
                if (Boolean.TRUE.equals(b)) {
                    mask |= f;
                }
            } catch (Throwable ignored) {
                // Unsupported flag query on this API level.
            }
        }
        return mask;
    }

    private JSONObject serializeAccessibility() throws JSONException {
        JSONObject a = new JSONObject();
        if (accessibilityManager == null) {
            a.put("isEnabled", false);
            a.put("isTouchExplorationEnabled", false);
            a.put("enabledServicesCount", 0);
            return a;
        }
        a.put("isEnabled", accessibilityManager.isEnabled());
        a.put("isTouchExplorationEnabled", accessibilityManager.isTouchExplorationEnabled());
        List<AccessibilityServiceInfo> services =
                accessibilityManager.getEnabledAccessibilityServiceList(
                        AccessibilityServiceInfo.FEEDBACK_ALL_MASK);
        a.put("enabledServicesCount", services != null ? services.size() : 0);
        return a;
    }

    private static double round6(float v) {
        if (Float.isNaN(v) || Float.isInfinite(v)) return 0.0;
        return Math.round(v * 1_000_000.0) / 1_000_000.0;
    }

    private static String toolTypeToString(int toolType) {
        switch (toolType) {
            case MotionEvent.TOOL_TYPE_FINGER:  return "FINGER";
            case MotionEvent.TOOL_TYPE_STYLUS:  return "STYLUS";
            case MotionEvent.TOOL_TYPE_MOUSE:   return "MOUSE";
            case MotionEvent.TOOL_TYPE_ERASER:  return "ERASER";
            default:                            return "UNKNOWN(" + toolType + ")";
        }
    }
}
