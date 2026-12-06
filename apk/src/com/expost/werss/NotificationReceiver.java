package com.expost.werss;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;

import org.json.JSONObject;

/**
 * 接收 Python 抓取进程的显式广播并发系统通知。
 *
 * 这样不需要常驻前台服务，也就没有无法划掉的服务通知；失败/调试通道异常
 * 发生时 Python 用 am broadcast 拉起本 Receiver。
 */
public class NotificationReceiver extends BroadcastReceiver {
    static final String ACTION = "com.expost.werss.NOTIFY";
    static final String ACTION_STOP = "com.expost.werss.STOP";
    static final String CHANNEL = "werss-alert";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            final PendingResult result = goAsync();
            new Thread(() -> {
                try {
                    Api.post("/api/stop", new JSONObject());
                } catch (Exception ignored) {
                } finally {
                    result.finish();
                }
            }, "werss-stop").start();
            return;
        }
        if (intent == null || !ACTION.equals(intent.getAction())) return;
        String title = intent.getStringExtra("title");
        String text = intent.getStringExtra("text");
        int id = intent.getIntExtra("id", 2001);
        if (title == null) title = "werss";
        if (text == null) text = "";

        if (Build.VERSION.SDK_INT >= 33
                && context.checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                != PackageManager.PERMISSION_GRANTED) {
            return;
        }
        NotificationManager nm = context.getSystemService(NotificationManager.class);
        if (nm == null || !nm.areNotificationsEnabled()) return;

        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel ch = new NotificationChannel(
                    CHANNEL, "werss 抓取提醒", NotificationManager.IMPORTANCE_HIGH);
            ch.setDescription("抓取失败、微信调试通道异常");
            ch.enableVibration(true);
            ch.setShowBadge(true);
            nm.createNotificationChannel(ch);
        }

        Intent open = new Intent(context, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent pi = PendingIntent.getActivity(context, id, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification n = new Notification.Builder(context, CHANNEL)
                .setSmallIcon(R.drawable.ic_werss_notify)
                .setContentTitle(title)
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text))
                .setContentIntent(pi)
                .setAutoCancel(true)
                .setColor(Ui.DANGER)
                .build();
        try {
            nm.notify(id, n);
        } catch (SecurityException ignored) {
        }
    }
}
