package com.expost.werss;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

public class LogsActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private boolean alive = true;
    private boolean busy = false;
    private TextView logView;
    private LinearLayout root;
    private LinearLayout dayBar;
    private JSONArray days = new JSONArray();
    private String daySig = "";
    private String selectedDate = "";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Ui.BAR);
        getWindow().setNavigationBarColor(Color.WHITE);
        int flags = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
        if (Build.VERSION.SDK_INT >= 26) flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        getWindow().getDecorView().setSystemUiVisibility(flags);
        build();
        refresh();
        ui.postDelayed(tick, 5000);
    }

    @Override
    protected void onDestroy() {
        alive = false;
        ui.removeCallbacksAndMessages(null);
        super.onDestroy();
    }

    private void build() {
        root = Ui.vertical(this);
        root.setBackgroundColor(Ui.BG);

        LinearLayout right = Ui.horizontal(this);
        TextView copy = Ui.action(this, "复制", Ui.LINK, v -> copy());
        right.addView(copy);
        root.addView(Ui.topBar(this, "系统日志", "‹", v -> finish(), right));
        addBorder();

        HorizontalScrollView dayScroll = new HorizontalScrollView(this);
        dayScroll.setHorizontalScrollBarEnabled(false);
        dayScroll.setBackgroundColor(Color.WHITE);
        dayBar = Ui.horizontal(this);
        dayBar.setPadding(Ui.dp(this, 12), Ui.dp(this, 6), Ui.dp(this, 12), Ui.dp(this, 6));
        dayScroll.addView(dayBar);
        root.addView(dayScroll, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
        addBorder();

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(Color.WHITE);
        logView = Ui.text(this, "加载中...", 12, Ui.TEXT, false);
        logView.setTypeface(Typeface.MONOSPACE);
        logView.setTextIsSelectable(true);
        logView.setPadding(Ui.dp(this, 14), Ui.dp(this, 12), Ui.dp(this, 14), Ui.dp(this, 24));
        scroll.addView(logView);
        root.addView(scroll, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        setContentView(root);
    }

    private void addBorder() {
        View v = new View(this);
        v.setBackgroundColor(Ui.LINE);
        root.addView(v, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(this, 1)));
    }

    private final Runnable tick = new Runnable() {
        @Override
        public void run() {
            if (!alive) return;
            refresh();
            ui.postDelayed(this, 5000);
        }
    };

    private void refresh() {
        if (busy) return;
        busy = true;
        final String wanted = selectedDate;
        new Thread(() -> {
            JSONArray ds = null;
            String body = null;
            String picked = wanted;
            try {
                JSONObject d = Api.get("/api/log/days");
                ds = d.optJSONArray("days");
                if (picked.isEmpty() && ds != null && ds.length() > 0) {
                    picked = ds.optString(0);
                }
                if (!picked.isEmpty()) {
                    JSONObject o = Api.get("/api/log?date=" + Api.enc(picked));
                    JSONArray lines = o.optJSONArray("lines");
                    if (lines != null) {
                        StringBuilder sb = new StringBuilder();
                        for (int i = 0; i < lines.length(); i++) {
                            sb.append(lines.optString(i)).append('\n');
                        }
                        body = sb.toString();
                    }
                }
            } catch (Exception ignored) {
            }
            final JSONArray fds = ds;
            final String fb = body;
            final String fp = picked;
            ui.post(() -> {
                busy = false;
                if (!alive) return;
                if (fds != null) updateDays(fds);
                if (selectedDate.isEmpty()) selectedDate = fp;
                if (!selectedDate.equals(fp)) {
                    refresh();
                    return;
                }
                logView.setText(fb == null ? "加载失败" : fb);
            });
        }).start();
    }

    private void updateDays(JSONArray ds) {
        String sig = ds.toString();
        days = ds;
        if (!sig.equals(daySig)) {
            daySig = sig;
            if (selectedDate.isEmpty() || !hasDay(ds, selectedDate)) {
                selectedDate = ds.length() > 0 ? ds.optString(0) : "";
            }
            renderDays();
        }
    }

    private boolean hasDay(JSONArray ds, String day) {
        for (int i = 0; i < ds.length(); i++) {
            if (day.equals(ds.optString(i))) return true;
        }
        return false;
    }

    private String dayLabel(String day) {
        String today = new SimpleDateFormat("yyyy-MM-dd", Locale.getDefault()).format(new Date());
        if (day.equals(today)) return "今天 · " + day.substring(5);
        return day.substring(5);
    }

    private void renderDays() {
        if (dayBar == null) return;
        dayBar.removeAllViews();
        if (days.length() == 0) {
            dayBar.addView(Ui.text(this, "暂无日志", 13, Ui.MUTED, false));
            return;
        }
        for (int i = 0; i < days.length(); i++) {
            final String day = days.optString(i);
            boolean active = day.equals(selectedDate);
            TextView chip = Ui.text(this, dayLabel(day), 13,
                    active ? Color.WHITE : Ui.TEXT, active);
            chip.setGravity(android.view.Gravity.CENTER);
            chip.setPadding(Ui.dp(this, 13), Ui.dp(this, 7),
                    Ui.dp(this, 13), Ui.dp(this, 7));
            chip.setBackground(Ui.round(this, active ? Ui.PRIMARY : Ui.INPUT, 16));
            chip.setOnClickListener(v -> {
                if (day.equals(selectedDate)) return;
                selectedDate = day;
                renderDays();
                refresh();
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.rightMargin = Ui.dp(this, 8);
            dayBar.addView(chip, lp);
        }
    }

    private void copy() {
        ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        if (cm == null) return;
        cm.setPrimaryClip(ClipData.newPlainText("werss log", logView.getText()));
        Toast.makeText(this, "已复制日志", Toast.LENGTH_SHORT).show();
    }
}
