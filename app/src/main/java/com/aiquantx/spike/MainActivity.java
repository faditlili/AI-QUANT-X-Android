package com.aiquantx.spike;

import android.app.Activity;
import android.app.ActivityManager;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.res.AssetFileDescriptor;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.system.Os;
import android.system.OsConstants;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.MappedByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Locale;

/**
 * Stage 0 spike. Throw-away measurement tool, not the product.
 *
 * It answers, on the real device: which Android version / page size / CPU features / RAM it has, whether an APK that
 * carries a very large stored asset installs and opens, how long it takes to copy that asset into app-private storage
 * with a SHA-256 check, and how a memory-mapped read of the copy behaves.
 */
public class MainActivity extends Activity {

    private static final String ASSET = "spike_model.bin";
    private static final long MIB = 1024L * 1024L;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final StringBuilder report = new StringBuilder();
    private volatile boolean running = false;

    private TextView output;
    private TextView status;
    private Button runButton;
    private Button deleteButton;
    private Button copyButton;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().getDecorView().setLayoutDirection(View.LAYOUT_DIRECTION_RTL);

        final int pad = dp(16);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(pad, pad, pad, pad);
        // Targeting API 35+ draws edge to edge: keep content clear of the system bars.
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            v.setPadding(pad + insets.getSystemWindowInsetLeft(), pad + insets.getSystemWindowInsetTop(),
                    pad + insets.getSystemWindowInsetRight(), pad + insets.getSystemWindowInsetBottom());
            return insets;
        });

        runButton = new Button(this);
        runButton.setText("اختبار استخراج النموذج التجريبي");
        runButton.setOnClickListener(v -> runExtractionTest());
        deleteButton = new Button(this);
        deleteButton.setText("حذف النسخة المستخرجة");
        deleteButton.setOnClickListener(v -> deleteExtracted());
        copyButton = new Button(this);
        copyButton.setText("نسخ النتيجة");
        copyButton.setOnClickListener(v -> copyReport());

        status = new TextView(this);
        status.setTextSize(14);

        output = new TextView(this);
        output.setTextSize(14);
        output.setTextIsSelectable(true);

        ScrollView scroll = new ScrollView(this);
        scroll.addView(output);

        root.addView(runButton);
        root.addView(deleteButton);
        root.addView(copyButton);
        root.addView(status);
        root.addView(scroll, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));
        setContentView(root);
        root.requestApplyInsets();

        append(deviceInfo());
    }

    // ---------------------------------------------------------------- device information

    private String deviceInfo() {
        StringBuilder sb = new StringBuilder();
        sb.append("== الجهاز ==\n");
        sb.append("Android ").append(Build.VERSION.RELEASE).append(" (API ").append(Build.VERSION.SDK_INT).append(")\n");
        sb.append(Build.MANUFACTURER).append(' ').append(Build.MODEL).append('\n');
        sb.append("ABIs: ").append(Arrays.toString(Build.SUPPORTED_ABIS)).append('\n');
        long page;
        try {
            page = Os.sysconf(OsConstants._SC_PAGESIZE);
        } catch (Throwable t) {
            page = -1;
        }
        sb.append("حجم صفحة الذاكرة: ").append(page).append(" bytes\n");

        ActivityManager am = (ActivityManager) getSystemService(Context.ACTIVITY_SERVICE);
        ActivityManager.MemoryInfo mi = new ActivityManager.MemoryInfo();
        am.getMemoryInfo(mi);
        sb.append("الذاكرة: الكلية ").append(mi.totalMem / MIB).append(" MiB، المتاحة ").append(mi.availMem / MIB)
                .append(" MiB، منخفضة=").append(mi.lowMemory).append('\n');
        sb.append("مساحة التخزين الحرة للتطبيق: ").append(getFilesDir().getUsableSpace() / MIB).append(" MiB\n");

        sb.append("المعالج: ").append(cpuSummary()).append('\n');

        File apk = new File(getPackageCodePath());
        sb.append("\n== هذا التطبيق ==\n");
        sb.append("حجم APK المثبّت: ").append(apk.length() / MIB).append(" MiB (").append(apk.length()).append(" bytes)\n");
        try {
            String[] names = getAssets().list("");
            sb.append("ملفات assets: ").append(Arrays.toString(names)).append('\n');
        } catch (Throwable t) {
            sb.append("تعذر سرد assets: ").append(t).append('\n');
        }
        sb.append('\n');
        return sb.toString();
    }

    private String cpuSummary() {
        int processors = 0;
        String features = null;
        try (BufferedReader br = new BufferedReader(new InputStreamReader(new FileInputStream("/proc/cpuinfo")))) {
            String line;
            while ((line = br.readLine()) != null) {
                if (line.startsWith("processor")) {
                    processors++;
                } else if (features == null && line.startsWith("Features")) {
                    features = line.substring(line.indexOf(':') + 1).trim();
                }
            }
        } catch (Throwable t) {
            return "تعذرت قراءة /proc/cpuinfo: " + t;
        }
        return processors + " أنوية. Features: " + (features == null ? "غير متاحة" : features);
    }

    // ---------------------------------------------------------------- extraction test

    private void runExtractionTest() {
        if (running) {
            return;
        }
        running = true;
        setButtonsEnabled(false);
        new Thread(() -> {
            StringBuilder r = new StringBuilder();
            try {
                extractionTest(r);
            } catch (Throwable t) {
                r.append("\nفشل الاختبار: ").append(t.getClass().getName()).append(": ").append(t.getMessage()).append('\n');
            } finally {
                running = false;
            }
            final String text = r.toString();
            ui.post(() -> {
                status.setText("");
                append(text);
                setButtonsEnabled(true);
            });
        }).start();
    }

    private void extractionTest(StringBuilder r) throws Exception {
        r.append("== اختبار الاستخراج ==\n");
        String expectedSha = readTextAsset("spike_model.sha256").trim();
        long expectedSize = Long.parseLong(readTextAsset("spike_model.size").trim());
        File dest = new File(getFilesDir(), ASSET);
        long freeBefore = getFilesDir().getUsableSpace();
        r.append("الحجم المتوقع: ").append(expectedSize).append(" bytes\n");
        r.append("المساحة الحرة قبل: ").append(freeBefore / MIB).append(" MiB\n");

        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        long copied = 0;
        long start = SystemClock.elapsedRealtime();
        try (AssetFileDescriptor afd = getAssets().openFd(ASSET)) {
            r.append("طول الملف داخل APK: ").append(afd.getLength()).append(" bytes\n");
            try (InputStream in = afd.createInputStream(); FileOutputStream outStream = new FileOutputStream(dest)) {
                byte[] buffer = new byte[(int) MIB];
                long nextProgress = 100 * MIB;
                int n;
                while ((n = in.read(buffer)) != -1) {
                    sha.update(buffer, 0, n);
                    outStream.write(buffer, 0, n);
                    copied += n;
                    if (copied >= nextProgress) {
                        final long done = copied;
                        ui.post(() -> status.setText("جارٍ النسخ: " + (done / MIB) + " MiB"));
                        nextProgress += 100 * MIB;
                    }
                }
                outStream.getFD().sync();
            }
        }
        long ms = Math.max(1, SystemClock.elapsedRealtime() - start);
        String actualSha = toHex(sha.digest());
        boolean sizeOk = copied == expectedSize && dest.length() == expectedSize;
        boolean shaOk = actualSha.equalsIgnoreCase(expectedSha);
        r.append("نُسخ: ").append(copied).append(" bytes خلال ").append(ms).append(" ms (")
                .append(String.format(Locale.US, "%.1f", (copied / (double) MIB) / (ms / 1000.0))).append(" MiB/s)\n");
        r.append("الحجم مطابق: ").append(sizeOk).append('\n');
        r.append("SHA-256 مطابق: ").append(shaOk).append('\n');
        r.append("المساحة الحرة بعد: ").append(getFilesDir().getUsableSpace() / MIB).append(" MiB\n");

        // A native runtime (llama.cpp) memory-maps the model; approximate that with a stride read of the first GiB.
        int mapLen = (int) Math.min(dest.length(), 1024L * MIB);
        long mapStart = SystemClock.elapsedRealtime();
        long checksum = 0;
        try (FileInputStream fis = new FileInputStream(dest); FileChannel channel = fis.getChannel()) {
            MappedByteBuffer mapped = channel.map(FileChannel.MapMode.READ_ONLY, 0, mapLen);
            for (int i = 0; i < mapLen; i += 4096) {
                checksum += mapped.get(i);
            }
        }
        long mapMs = Math.max(1, SystemClock.elapsedRealtime() - mapStart);
        r.append("قراءة mmap لأول ").append(mapLen / MIB).append(" MiB: ").append(mapMs).append(" ms (checksum ")
                .append(checksum).append(")\n");
        r.append(sizeOk && shaOk ? "النتيجة: نجاح\n" : "النتيجة: فشل (راجع الأسطر أعلاه)\n");
    }

    private void deleteExtracted() {
        File dest = new File(getFilesDir(), ASSET);
        boolean existed = dest.exists();
        boolean deleted = existed && dest.delete();
        append("حذف النسخة المستخرجة: " + (existed ? (deleted ? "تم" : "فشل") : "لا توجد نسخة") + "\n"
                + "المساحة الحرة الآن: " + getFilesDir().getUsableSpace() / MIB + " MiB\n\n");
    }

    private void copyReport() {
        ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        cm.setPrimaryClip(ClipData.newPlainText("aiqx-spike", report.toString()));
        status.setText("نُسخت النتيجة إلى الحافظة");
    }

    // ---------------------------------------------------------------- helpers

    private String readTextAsset(String name) throws Exception {
        try (InputStream in = getAssets().open(name)) {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[1024];
            int n;
            while ((n = in.read(buf)) != -1) {
                bos.write(buf, 0, n);
            }
            return new String(bos.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    private static String toHex(byte[] bytes) {
        StringBuilder sb = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) {
            sb.append(String.format(Locale.US, "%02x", b));
        }
        return sb.toString();
    }

    private void append(String text) {
        report.append(text);
        output.setText(report.toString());
    }

    private void setButtonsEnabled(boolean enabled) {
        runButton.setEnabled(enabled);
        deleteButton.setEnabled(enabled);
        copyButton.setEnabled(enabled);
    }

    private int dp(int value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }
}
