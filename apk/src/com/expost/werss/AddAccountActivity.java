package com.expost.werss;

import android.app.Activity;
import android.app.TimePickerDialog;
import android.graphics.Color;
import android.os.Bundle;
import android.text.InputType;
import android.view.View;
import android.view.ViewGroup;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.util.Calendar;

public class AddAccountActivity extends Activity {
    private EditText name;
    private EditText slug;
    private TextView schedule;
    private LinearLayout root;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Ui.BAR);
        getWindow().setNavigationBarColor(Color.WHITE);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
        build();
    }

    private void build() {
        root = Ui.vertical(this);
        root.setBackgroundColor(Ui.BG);
        root.addView(Ui.topBar(this, "添加公众号", "‹", v -> finish(), null));
        addBorder();

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout body = Ui.vertical(this);
        body.setPadding(Ui.dp(this, 16), Ui.dp(this, 12), Ui.dp(this, 16), Ui.dp(this, 28));
        scroll.addView(body);

        body.addView(label("公众号名称"));
        name = field("例如 果壳", "", InputType.TYPE_CLASS_TEXT);
        body.addView(name, fieldLp());

        body.addView(label("slug"));
        slug = field("英文、数字，例如 guoke", "", InputType.TYPE_CLASS_TEXT);
        body.addView(slug, fieldLp());

        body.addView(label("每日抓取时间"));
        schedule = Ui.text(this, "09:30", 16, Ui.TEXT, false);
        schedule.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        schedule.setPadding(Ui.dp(this, 12), Ui.dp(this, 12), Ui.dp(this, 12), Ui.dp(this, 12));
        schedule.setOnClickListener(v -> pickTime());
        body.addView(schedule, fieldLp());

        TextView hint = Ui.text(this, "时间格式 24 小时制，例如 09:30。\n点上方时间可以重新选择。",
                12, Ui.MUTED, false);
        hint.setPadding(0, Ui.dp(this, 2), 0, Ui.dp(this, 16));
        body.addView(hint);

        body.addView(Ui.button(this, "添加", Ui.PRIMARY, Color.WHITE, v -> save()),
                Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(scroll, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        setContentView(root);
    }

    private TextView label(String s) {
        TextView t = Ui.text(this, s, 13, Ui.MUTED, false);
        t.setPadding(0, Ui.dp(this, 12), 0, Ui.dp(this, 5));
        return t;
    }

    private EditText field(String hint, String value, int type) {
        EditText e = Ui.input(this, hint, value, type);
        e.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        return e;
    }

    private LinearLayout.LayoutParams fieldLp() {
        return new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
    }

    private void pickTime() {
        int h = 9, m = 30;
        String[] parts = schedule.getText().toString().split(":");
        try {
            h = Integer.parseInt(parts[0]);
            m = Integer.parseInt(parts[1]);
        } catch (Exception ignored) {
        }
        new TimePickerDialog(this, (view, hour, minute) -> {
            schedule.setText(String.format(java.util.Locale.US, "%02d:%02d", hour, minute));
        }, h, m, true).show();
    }

    private void save() {
        String n = name.getText().toString().trim();
        String s = slug.getText().toString().trim();
        String t = schedule.getText().toString().trim();
        if (n.isEmpty() || s.isEmpty()) {
            Toast.makeText(this, "名称和 slug 都要填", Toast.LENGTH_SHORT).show();
            return;
        }
        new Thread(() -> {
            try {
                JSONObject r = Api.post("/api/accounts", new JSONObject()
                        .put("action", "add").put("name", n).put("slug", s).put("schedule", t));
                runOnUiThread(() -> {
                    if (r.has("error")) {
                        Toast.makeText(this, r.optString("error"), Toast.LENGTH_SHORT).show();
                        return;
                    }
                    Toast.makeText(this, "已添加 " + n, Toast.LENGTH_SHORT).show();
                    finish();
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "添加失败：" + e.getMessage(),
                        Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void addBorder() {
        android.view.View v = new android.view.View(this);
        v.setBackgroundColor(Ui.LINE);
        root.addView(v, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(this, 1)));
    }
}
