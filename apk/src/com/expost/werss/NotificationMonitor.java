package com.expost.werss;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Build;

import org.json.JSONObject;

/**
 * 后台轮询本地 API：抓取失败或微信调试通道失效时发系统通知。
 *
 * Python 进程本身不能可靠地调用 Android NotificationManager，所以由
 * foreground service 里的这个线程负责。轮询只读 /api/state，不触发抓取。
 */
final class NotificationMonitor {
    static final String CHANNEL_ALERT = "werss-alert";
    private static final String PREFS = "werss_notify";
    private static final int ID_ALERT = 2001;
    private static final int ID_FAIL = 2002;
    private final Context ctx;
    private volatile boolean alive = true;
    private Thread thread;

    NotificationMonitor(Context ctx) {
        this.ctx = ctx.getApplicationContext();
        createChannel();
    }

    void start() {
        if (thread != null) return;
        thread = new Thread(this::loop, "werss-notify");
        thread.start();
    }

    void stop() {
        alive = false;
        if (thread != null) thread.interrupt();
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT < 26) return;
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm == null) return;
        NotificationChannel ch = new NotificationChannel(
                CHANNEL_ALERT, "werss 抓取提醒", NotificationManager.IMPORTANCE_HIGH);
        ch.setDescription("抓取失败、微信调试通道异常");
        ch.enableVibration(true);
        ch.setShowBadge(true);
        nm.createNotificationChannel(ch);
    }

    private void loop() {
        while (alive) {
            try {
                check();
            } catch (Exception ignored) {
            }
            try {
                Thread.sleep(15000);
            } catch (InterruptedException e) {
                return;
            }
        }
    }

    private void check() throws Exception {
        JSONObject state = Api.get("/api/state");
        SharedPreferences p = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        JSONObject alert = state.optJSONObject("alert");
        boolean alertActive = alert != null;

        if (alertActive) {
            String key = alert.optString("since", "") + "|" + alert.optString("epoch", "");
            if (!key.equals(p.getString("alert_key", ""))) {
                String msg = alert.optString("message", "微信调试通道异常");
                String title = msg.contains("调试") ? "微信调试未开启" : "抓取通道异常";
                String body = msg + "\n点按打开 werss；在微信打开 debugxweb.qq.com/?inspector=true 后重试。";
                if (notify(ID_ALERT, title, body)) {
                    p.edit().putString("alert_key", key).apply();
                }
            }
        } else {
            p.edit().remove("alert_key").apply();
        }

        JSONObject last = state.optJSONObject("last");
        if (last != null) {
            String id = last.optString("id", "");
            if (!id.isEmpty() && !id.equals(p.getString("last_run_id", ""))) {
                String runState = last.optString("state", "");
                boolean failed = "失败".equals(runState);
                // 通道异常本身已经有一条更具体通知，避免同一轮重复弹两条。
                if (!failed || !alertActive) {
                    boolean notified = true;
                    if (failed) {
                        String title = "抓取失败 · " + last.optString("title", "");
                        String body = last.optString("summary", "抓取任务失败");
                        notified = notify(ID_FAIL, title, body);
                    }
                    // 没拿到通知权限时不要标记已读，授权后下轮还能补发。
                    if (notified) p.edit().putString("last_run_id", id).apply();
                } else {
                    p.edit().putString("last_run_id", id).apply();
                }
            }
        }
    }

    private boolean notify(int id, String title, String body) {
        if (Build.VERSION.SDK_INT >= 33
                && ctx.checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                != PackageManager.PERMISSION_GRANTED) {
            return false;
        }
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm == null || !nm.areNotificationsEnabled()) return false;
        Intent open = new Intent(ctx, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent pi = PendingIntent.getActivity(ctx, id, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification n = new Notification.Builder(ctx, CHANNEL_ALERT)
                .setSmallIcon(android.R.drawable.stat_notify_error)
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(new Notification.BigTextStyle().bigText(body))
                .setContentIntent(pi)
                .setAutoCancel(true)
                .setColor(Ui.DANGER)
                .setOnlyAlertOnce(false)
                .build();
        try {
            nm.notify(id, n);
        } catch (SecurityException e) {
            return false;
        }
        return true;
    }
}
