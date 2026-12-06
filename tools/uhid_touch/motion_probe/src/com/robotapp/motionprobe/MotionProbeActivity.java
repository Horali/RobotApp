package com.robotapp.motionprobe;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.hardware.input.InputManager;
import android.os.Build;
import android.os.Bundle;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.Gravity;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.view.VerifiedInputEvent;
import android.view.VerifiedMotionEvent;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityManager;
import android.widget.FrameLayout;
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
import java.util.List;
import java.util.Locale;

/**
 * Full-screen probe Activity that captures every MotionEvent (plus all batched
 * historical samples) and logs JSONL to both:
 *   - /sdcard/Android/data/com.robotapp.motionprobe/files/events.jsonl
 *   - Logcat tag "MotionProbe" (adb logcat -d -s MotionProbe:I)
 *
 * On ACTION_DOWN, ACTION_UP, and ACTION_CANCEL, also records InputDevice
 * metadata, InputManager.verifyInputEvent() attestation, and
 * AccessibilityManager state.
 */
public final class MotionProbeActivity extends Activity {
    private static final String TAG = "MotionProbe";
    private static final String LOG_FILE_NAME = "events.jsonl";

    private InputManager inputManager;
    private AccessibilityManager accessibilityManager;
    private TextView statusView;
    private BufferedWriter fileWriter;
    private File logFile;
    private long seq = 0L;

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

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#101418"));

        statusView = new TextView(this);
        statusView.setTextColor(Color.parseColor("#E6EDF3"));
        statusView.setTextSize(13f);
        statusView.setTypeface(Typeface.MONOSPACE);
        statusView.setPadding(36, 96, 36, 36);
        statusView.setGravity(Gravity.TOP | Gravity.START);
        root.addView(statusView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT));

        setContentView(root);

        boolean clear = getIntent() != null && getIntent().getBooleanExtra("clear", false);
        openLogFile(clear);
        emitSnapshot();
        updateOverlay("MotionProbe ready\nFile: " + (logFile != null ? logFile.getAbsolutePath() : "<none>"));
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (intent != null && intent.getBooleanExtra("clear", false)) {
            seq = 0L;
            openLogFile(true);
            emitSnapshot();
            updateOverlay("MotionProbe cleared\nFile: " + (logFile != null ? logFile.getAbsolutePath() : "<none>"));
        }
    }

    @Override
    protected void onDestroy() {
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
        Log.i(TAG, line);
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
        recordMotionEvent(ev, "touch");
        return true;
    }

    @Override
    public boolean dispatchGenericMotionEvent(MotionEvent ev) {
        recordMotionEvent(ev, "generic");
        return true;
    }

    private void recordMotionEvent(MotionEvent ev, String channel) {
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

        try {
            JSONObject obj = new JSONObject();
            obj.put("type", "motion");
            obj.put("channel", channel);
            obj.put("seq", currentSeq);
            obj.put("wallMs", System.currentTimeMillis());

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

            if (isBoundary || (currentSeq % 5 == 0)) {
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
