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
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

public class LogsActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private boolean alive = true;
    private boolean busy = false;
    private TextView logView;
    private LinearLayout root;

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
        new Thread(() -> {
            String body = null;
            try {
                JSONObject o = Api.get("/api/log");
                JSONArray lines = o.optJSONArray("lines");
                if (lines != null) {
                    StringBuilder sb = new StringBuilder();
                    for (int i = 0; i < lines.length(); i++) {
                        sb.append(lines.optString(i)).append('\n');
                    }
                    body = sb.toString();
                }
            } catch (Exception ignored) {
            }
            final String fb = body;
            ui.post(() -> {
                busy = false;
                if (!alive || fb == null) return;
                logView.setText(fb);
            });
        }).start();
    }

    private void copy() {
        ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        if (cm == null) return;
        cm.setPrimaryClip(ClipData.newPlainText("werss log", logView.getText()));
        Toast.makeText(this, "已复制日志", Toast.LENGTH_SHORT).show();
    }
}
