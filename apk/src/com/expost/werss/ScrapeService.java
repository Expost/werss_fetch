package com.expost.werss;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

public class ScrapeService extends Service {
    static final int PORT = 18765;
    static final String ACTION_RESTART = "com.expost.werss.RESTART";

    private static final String CHANNEL = "werss-running";
    private static final int NOTE_ID = 1;

    private volatile boolean alive = true;
    private volatile boolean healthRunning = false;
    private volatile boolean manualRestart = false;
    private volatile Process proc;
    private volatile Thread worker;
    private volatile String noteText = "正在启动抓取服务";
    private volatile int backoffMs = 5000;
    private volatile boolean jobRunning = false;
    private volatile String jobTitle = "";

    @Override
    public void onCreate() {
        super.onCreate();
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = getSystemService(NotificationManager.class);
            if (nm != null) {
                NotificationChannel ch = new NotificationChannel(CHANNEL, "抓取服务",
                        NotificationManager.IMPORTANCE_LOW);
                ch.setDescription("后台抓取服务运行状态");
                ch.setShowBadge(false);
                ch.setSound(null, null);
                ch.enableVibration(false);
                ch.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
                nm.createNotificationChannel(ch);
            }
        }
    }

    private Notification foreground(String text) {
        Intent open = new Intent(this, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent pi = PendingIntent.getActivity(this, 1, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, CHANNEL)
                : new Notification.Builder(this);
        String title = jobRunning && !jobTitle.isEmpty()
                ? "正在抓取 · " + jobTitle : "公众号抓取";
        String body = jobRunning
                ? "下拉通知栏，点「停止抓取」可终止当前任务" : text;
        b.setSmallIcon(R.drawable.ic_werss_notify)
                .setContentTitle(title)
                .setContentText(body)
                .setContentIntent(pi)
                .setColor(Ui.PRIMARY)
                .setShowWhen(false)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setCategory(Notification.CATEGORY_SERVICE)
                .setVisibility(Notification.VISIBILITY_PUBLIC);
        if (jobRunning) {
            Intent stop = new Intent(this, NotificationReceiver.class)
                    .setAction(NotificationReceiver.ACTION_STOP);
            PendingIntent stopPi = PendingIntent.getBroadcast(this, 2, stop,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            b.addAction(new Notification.Action.Builder(
                    R.drawable.ic_werss_notify, "停止抓取", stopPi).build());
        }
        return b.build();
    }

    private void updateNotification() {
        try {
            startForeground(NOTE_ID, foreground(noteText));
        } catch (Exception ignored) {
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        startForeground(NOTE_ID, foreground(noteText));
        if (worker == null || !worker.isAlive()) {
            worker = new Thread(this::supervise, "werss-supervisor");
            worker.start();
        }
        if (intent != null && ACTION_RESTART.equals(intent.getAction())) {
            new Thread(this::restartPython, "werss-restart").start();
        }
        return START_STICKY;
    }

    private void restartPython() {
        status("正在重启抓取服务...");
        manualRestart = true;
        noteText = "正在重启抓取服务";
        updateNotification();
        killPython(proc);
    }

    private void supervise() {
        while (alive) {
            try {
                if (!prepare()) {
                    noteText = "运行环境异常，稍后重试";
                    updateNotification();
                    sleep(30000);
                    continue;
                }
                status("启动抓取服务...");
                noteText = "正在启动抓取服务";
                updateNotification();
                killPython(proc);
                sleep(500);

                File files = getFilesDir();
                File app = new File(files, "app");
                File runtime = new File(files, "runtime");
                String py = new File(runtime, "usr/bin/python3.14").getAbsolutePath();
                String home = app.getAbsolutePath();
                String cmd = "cd '" + home + "'"
                        + " && WERSS_HOME='" + home + "'"
                        + " WERSS_PORT=" + PORT
                        + " PYTHONHOME='" + new File(runtime, "usr").getAbsolutePath() + "'"
                        + " LD_LIBRARY_PATH='" + new File(runtime, "usr/lib").getAbsolutePath() + "'"
                        + " PATH=/sbin:/system/bin:/system/xbin"
                        + " '" + py + "' -m mobile.web >> '" + home + "/web.log' 2>&1";

                Process p = new ProcessBuilder(suPath(), "-c", cmd)
                        .redirectErrorStream(true).start();
                proc = p;
                jobRunning = false;
                jobTitle = "";
                readOutput(p);
                noteText = "抓取服务在线";
                updateNotification();
                startHealth(p);
                startJobPoll(p);

                int code = p.waitFor();
                healthRunning = false;
                jobRunning = false;
                jobTitle = "";
                proc = null;
                if (!alive) break;
                boolean requested = manualRestart;
                manualRestart = false;
                status("抓取服务退出: " + code);
                if (!requested) {
                    notifyCrash("抓取服务已停止",
                            "Python 服务退出（" + code + "），正在自动重启。");
                }
                noteText = requested ? "正在重启抓取服务" : "抓取服务已退出，正在重启";
                updateNotification();
                sleep(requested ? 1000 : backoffMs);
                if (backoffMs < 60000) backoffMs *= 2;
            } catch (Exception e) {
                status("抓取服务异常: " + e);
                notifyCrash("抓取服务异常", String.valueOf(e));
                noteText = "抓取服务异常，稍后重启";
                updateNotification();
                sleep(backoffMs);
                if (backoffMs < 60000) backoffMs *= 2;
            }
        }
    }

    private boolean prepare() {
        File files = getFilesDir();
        File app = new File(files, "app");
        File runtime = new File(files, "runtime");
        try {
            if (!new File(runtime, "usr/bin/python3.14").isFile()
                    || !new File(app, "mobile/web.py").isFile()) {
                status("解压内置运行时（首次约 1 分钟）...");
                noteText = "正在解压运行环境";
                updateNotification();
                File tgz = new File(files, "bootstrap.tar.gz");
                if (!tgz.isFile() || tgz.length() < 10_000_000L) {
                    copyAsset("bootstrap.tar.gz", tgz);
                }
                String cmd = "/system/bin/tar xzf '" + tgz.getAbsolutePath() + "' -C '" + files.getAbsolutePath() + "'";
                RootResult r = root(cmd, 900);
                if (r.code != 0) {
                    status("解压失败: " + r.tail());
                    return false;
                }
                tgz.delete();
            }
            status("检查 root...");
            noteText = "正在检查权限";
            updateNotification();
            RootResult id = root("id", 30);
            if (id.code != 0 || !id.out.contains("uid=0")) {
                status("需要 root 权限: " + id.tail());
                noteText = "需要 root 权限";
                updateNotification();
                return false;
            }
            return true;
        } catch (Exception e) {
            status("准备运行环境失败: " + e);
            return false;
        }
    }

    private void readOutput(Process p) {
        new Thread(() -> {
            try (BufferedReader br = new BufferedReader(new InputStreamReader(p.getInputStream()))) {
                String line;
                while ((line = br.readLine()) != null) status(line);
            } catch (IOException ignored) {
            }
        }, "werss-py-output").start();
    }

    private void startHealth(Process p) {
        healthRunning = true;
        new Thread(() -> {
            int fails = 0;
            long started = System.currentTimeMillis();
            while (alive && healthRunning && proc == p && p.isAlive()) {
                try {
                    Thread.sleep(10000);
                } catch (InterruptedException e) {
                    return;
                }
                if (!healthRunning || proc != p || !p.isAlive()) return;
                try {
                    JSONObject h = Api.get("/api/health");
                    if (h.optBoolean("ok", false)) {
                        fails = 0;
                        backoffMs = 5000;
                    } else {
                        fails++;
                    }
                } catch (Exception e) {
                    // 首次启动/解压期间允许较长宽限；持续无响应才算挂死。
                    if (System.currentTimeMillis() - started < 60000) continue;
                    fails++;
                }
                if (fails >= 3) {
                    status("抓取服务健康检查连续失败，重启");
                    noteText = "抓取服务无响应，正在重启";
                    updateNotification();
                    notifyCrash("抓取服务无响应", "健康检查连续失败，正在重启。");
                    killPython(p);
                    return;
                }
            }
        }, "werss-health").start();
    }

    private void startJobPoll(Process p) {
        new Thread(() -> {
            boolean prevRunning = false;
            String prevTitle = "";
            while (alive && proc == p && p.isAlive()) {
                try {
                    JSONObject s = Api.get("/api/state");
                    JSONObject running = s.optJSONObject("running");
                    boolean now = running != null;
                    String title = now ? running.optString("title", "") : "";
                    if (now != prevRunning || !title.equals(prevTitle)) {
                        prevRunning = now;
                        prevTitle = title;
                        jobRunning = now;
                        jobTitle = title;
                        updateNotification();
                    }
                } catch (Exception ignored) {
                }
                try {
                    Thread.sleep(2500);
                } catch (InterruptedException e) {
                    return;
                }
            }
            if (jobRunning) {
                jobRunning = false;
                jobTitle = "";
                updateNotification();
            }
        }, "werss-job-poll").start();
    }

    private void killPython(Process p) {
        healthRunning = false;
        try {
            if (p != null) p.destroy();
        } catch (Exception ignored) {
        }
        root("for p in $(pidof python3.14); do kill $p; done", 20);
    }

    private void notifyCrash(String title, String text) {
        Intent i = new Intent(this, NotificationReceiver.class);
        i.setAction(NotificationReceiver.ACTION);
        i.putExtra("id", 2003);
        i.putExtra("title", title);
        i.putExtra("text", text);
        sendBroadcast(i);
    }

    private void status(String msg) {
        try (FileOutputStream out = new FileOutputStream(new File(getFilesDir(), "status.txt"))) {
            out.write((msg == null ? "" : msg).getBytes(StandardCharsets.UTF_8));
        } catch (IOException ignored) {
        }
    }

    private void copyAsset(String name, File out) throws IOException {
        File tmp = new File(out.getAbsolutePath() + ".part");
        try (InputStream in = getAssets().open(name);
             OutputStream os = new FileOutputStream(tmp)) {
            byte[] buf = new byte[1 << 20];
            int n;
            long total = 0;
            while ((n = in.read(buf)) > 0) {
                os.write(buf, 0, n);
                total += n;
                if (total % (20L << 20) < (1 << 20)) status("复制运行时 " + (total >> 20) + " MB");
            }
        }
        if (!tmp.renameTo(out)) {
            try (InputStream in = new java.io.FileInputStream(tmp);
                 OutputStream os = new FileOutputStream(out)) {
                byte[] buf = new byte[1 << 20];
                int n;
                while ((n = in.read(buf)) > 0) os.write(buf, 0, n);
            }
            tmp.delete();
        }
    }

    private String suPath() {
        for (String p : new String[]{"/sbin/su", "/system/xbin/su", "/system/bin/su"}) {
            if (new File(p).canExecute()) return p;
        }
        return "su";
    }

    private void sleep(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    private static class RootResult {
        int code;
        String out;

        String tail() {
            return out.length() > 300 ? out.substring(out.length() - 300) : out;
        }
    }

    private RootResult root(String cmd, long timeoutSec) {
        RootResult r = new RootResult();
        StringBuilder sb = new StringBuilder();
        Process p = null;
        try {
            p = new ProcessBuilder(suPath(), "-c", cmd).redirectErrorStream(true).start();
            try (BufferedReader br = new BufferedReader(new InputStreamReader(p.getInputStream()))) {
                String line;
                while ((line = br.readLine()) != null) sb.append(line).append('\n');
            }
            long until = System.currentTimeMillis() + timeoutSec * 1000;
            while (System.currentTimeMillis() < until) {
                try {
                    r.code = p.exitValue();
                    break;
                } catch (IllegalThreadStateException e) {
                    Thread.sleep(200);
                }
            }
            if (p.isAlive()) {
                p.destroy();
                r.code = -9;
            }
        } catch (Exception e) {
            r.code = -1;
            sb.append(e);
        } finally {
            if (p != null) p.destroy();
        }
        r.out = sb.toString();
        return r;
    }

    @Override
    public void onDestroy() {
        alive = false;
        healthRunning = false;
        manualRestart = true;
        killPython(proc);
        stopForeground(true);
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }
}
