package com.expost.werss;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;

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
    private static final String CHANNEL = "werss-boot";
    private Thread worker;

    @Override
    public void onCreate() {
        super.onCreate();
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = getSystemService(NotificationManager.class);
            if (nm != null) {
                NotificationChannel ch = new NotificationChannel(CHANNEL, "werss 启动",
                        NotificationManager.IMPORTANCE_MIN);
                ch.setShowBadge(false);
                ch.setSound(null, null);
                ch.enableVibration(false);
                nm.createNotificationChannel(ch);
            }
        }
    }

    private Notification bootNotification() {
        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, CHANNEL)
                : new Notification.Builder(this);
        return b.setContentTitle("werss")
                .setContentText("正在启动抓取服务")
                .setSmallIcon(android.R.drawable.stat_sys_download)
                .setOngoing(false)
                .setPriority(Notification.PRIORITY_MIN)
                .build();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        startForeground(1, bootNotification());
        if (intent != null && ACTION_RESTART.equals(intent.getAction())) {
            new Thread(this::restartServer, "werss-restart").start();
            return START_STICKY;
        }
        if (worker == null || !worker.isAlive()) {
            worker = new Thread(this::bootstrapAndRun, "werss-boot");
            worker.start();
        } else {
            // Activity 每次 resume 都会 startService；已有 worker 时立即撤掉临时前台通知。
            stopForeground(STOP_FOREGROUND_REMOVE);
        }
        return START_STICKY;
    }

    private void restartServer() {
        status("正在重启抓取服务...");
        root("for p in $(pidof python3.14); do kill $p; done", 30);
        try { Thread.sleep(800); } catch (InterruptedException ignored) {}
        worker = new Thread(this::bootstrapAndRun, "werss-boot");
        worker.start();
    }

    private void status(String msg) {
        try (FileOutputStream out = new FileOutputStream(new File(getFilesDir(), "status.txt"))) {
            out.write(msg.getBytes(StandardCharsets.UTF_8));
        } catch (IOException ignored) {}
    }

    private void bootstrapAndRun() {
        File files = getFilesDir();
        File app = new File(files, "app");
        File runtime = new File(files, "runtime");
        try {
            if (!new File(runtime, "usr/bin/python3.14").isFile()
                    || !new File(app, "mobile/web.py").isFile()) {
                status("解压内置运行时（首次约 1 分钟）...");
                File tgz = new File(files, "bootstrap.tar.gz");
                if (!tgz.isFile() || tgz.length() < 10_000_000L) {
                    copyAsset("bootstrap.tar.gz", tgz);
                }
                status("释放文件...");
                String cmd = "/system/bin/tar xzf '" + tgz.getAbsolutePath() + "' -C '" + files.getAbsolutePath() + "'";
                RootResult r = root(cmd, 900);
                if (r.code != 0) {
                    status("解压失败: " + r.tail());
                    return;
                }
                tgz.delete();
            }
            status("检查 root...");
            RootResult id = root("id", 30);
            if (id.code != 0 || !id.out.contains("uid=0")) {
                status("需要 root 权限: " + id.tail());
                return;
            }
            // 迁移现有 Termux 数据（只补空库，不覆盖 APK 自己的数据）
            File apkDb = new File(app, "werss.db");
            if (!apkDb.exists()) {
                root("if [ -f /data/data/com.termux/files/home/werss_app/werss.db ]; then "
                        + "cp /data/data/com.termux/files/home/werss_app/werss.db '" + apkDb.getAbsolutePath() + "'; "
                        + "fi", 60);
            }
            status("启动抓取服务...");
            String py = new File(runtime, "usr/bin/python3.14").getAbsolutePath();
            String home = app.getAbsolutePath();
            // 服务重启时先结束旧的 APK Python，避免端口占用
            root("pkill -f '" + py + "' || true", 20);
            Thread.sleep(500);
            String cmd = "cd '" + home + "'"
                    + " && WERSS_HOME='" + home + "'"
                    + " WERSS_PORT=" + PORT
                    + " PYTHONHOME='" + new File(runtime, "usr").getAbsolutePath() + "'"
                    + " LD_LIBRARY_PATH='" + new File(runtime, "usr/lib").getAbsolutePath() + "'"
                    + " PATH=/sbin:/system/bin:/system/xbin"
                    + " '" + py + "' -m mobile.web >> '" + home + "/web.log' 2>&1";
            status("服务运行中（端口 " + PORT + "）");
            Process p = new ProcessBuilder(suPath(), "-c", cmd)
                    .redirectErrorStream(true).start();
            // 启动完成后立即退出前台，避免常驻通知；Python 以 root 进程继续运行，
            // 失败/调试异常通过 am broadcast 交给 NotificationReceiver。
            stopForeground(STOP_FOREGROUND_REMOVE);
            try (BufferedReader br = new BufferedReader(new InputStreamReader(p.getInputStream()))) {
                String line;
                while ((line = br.readLine()) != null) {
                    status(line);
                }
            }
            int code = p.waitFor();
            status("服务退出: " + code + "，查看 web.log");
        } catch (Exception e) {
            status("启动异常: " + e);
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
    public IBinder onBind(Intent intent) { return null; }
}
