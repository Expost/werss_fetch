package com.expost.werss;

import android.app.Activity;
import android.app.TimePickerDialog;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

public class AddAccountActivity extends Activity {
    private boolean editing;
    private EditText name;
    private EditText slug;
    private LinearLayout root;
    private LinearLayout timesBox;
    private final List<TimeEntry> entries = new ArrayList<>();

    private interface TimeCallback {
        void on(String time);
    }

    private static class TimeEntry {
        LinearLayout row;
        TextView value;
        String time;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        editing = getIntent().getBooleanExtra("edit", false);
        getWindow().setStatusBarColor(Ui.BAR);
        getWindow().setNavigationBarColor(Color.WHITE);
        int flags = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
        if (Build.VERSION.SDK_INT >= 26) flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        getWindow().getDecorView().setSystemUiVisibility(flags);
        build();
        if (editing) {
            name.setText(getIntent().getStringExtra("name"));
            slug.setText(getIntent().getStringExtra("slug"));
            slug.setEnabled(false);
            slug.setTextColor(Ui.MUTED);
            for (String t : splitTimes(getIntent().getStringExtra("schedules"))) addTime(t);
        } else {
            addTime("09:30");
        }
    }

    private void build() {
        root = Ui.vertical(this);
        root.setBackgroundColor(Ui.BG);
        root.addView(Ui.topBar(this, editing ? "编辑公众号" : "添加公众号",
                "‹", v -> finish(), null));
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

        body.addView(label("抓取时间（可添加多个）"));
        timesBox = Ui.vertical(this);
        body.addView(timesBox);
        TextView add = Ui.button(this, "+ 添加时间", Color.WHITE, Ui.LINK, v -> pickTime("09:30", this::addTime));
        body.addView(add, fieldLp());

        TextView hint = Ui.text(this,
                "每天在这些时间各跑一次；时间会在计划点附近随机偏移（默认 ±90 分钟），不会按天跳过。",
                12, Ui.MUTED, false);
        hint.setPadding(0, 0, 0, Ui.dp(this, 16));
        body.addView(hint);

        body.addView(Ui.button(this, editing ? "保存" : "添加", Ui.PRIMARY, Color.WHITE,
                        v -> save()),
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
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = Ui.dp(this, 8);
        return lp;
    }

    private void addTime(String t) {
        for (TimeEntry e : entries) {
            if (e.time.equals(t)) return;
        }
        final TimeEntry entry = new TimeEntry();
        entry.time = t;
        LinearLayout row = Ui.horizontal(this);
        row.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        row.setPadding(Ui.dp(this, 12), 0, Ui.dp(this, 8), 0);
        row.setMinimumHeight(Ui.dp(this, 44));
        entry.row = row;

        TextView value = Ui.text(this, t, 16, Ui.TEXT, false);
        value.setGravity(Gravity.CENTER_VERTICAL);
        value.setPadding(0, Ui.dp(this, 10), 0, Ui.dp(this, 10));
        value.setOnClickListener(v -> pickTime(entry.time, nt -> {
            entry.time = nt;
            entry.value.setText(nt);
        }));
        entry.value = value;
        row.addView(value, Ui.lp(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));

        TextView remove = Ui.text(this, "×", 22, Ui.DANGER, false);
        remove.setGravity(Gravity.CENTER);
        remove.setOnClickListener(v -> {
            entries.remove(entry);
            timesBox.removeView(entry.row);
        });
        row.addView(remove, Ui.lp(Ui.dp(this, 40), Ui.dp(this, 44)));
        entries.add(entry);
        timesBox.addView(row, fieldLp());
    }

    private void pickTime(String current, TimeCallback cb) {
        int h = 9, m = 30;
        String[] parts = current.split(":");
        try {
            h = Integer.parseInt(parts[0]);
            m = Integer.parseInt(parts[1]);
        } catch (Exception ignored) {
        }
        new TimePickerDialog(this, (view, hour, minute) ->
                cb.on(String.format(Locale.US, "%02d:%02d", hour, minute)),
                h, m, true).show();
    }

    private List<String> splitTimes(String raw) {
        List<String> out = new ArrayList<>();
        if (raw != null) {
            for (String s : raw.split("[,，/\\s]+")) {
                if (s.matches("^([01]\\d|2[0-3]):[0-5]\\d$") && !out.contains(s)) out.add(s);
            }
        }
        if (out.isEmpty()) out.add("09:30");
        return out;
    }

    private void save() {
        String n = name.getText().toString().trim();
        String s = slug.getText().toString().trim();
        if (n.isEmpty() || s.isEmpty()) {
            Toast.makeText(this, "名称和 slug 都要填", Toast.LENGTH_SHORT).show();
            return;
        }
        if (entries.isEmpty()) {
            Toast.makeText(this, "至少设置一个抓取时间", Toast.LENGTH_SHORT).show();
            return;
        }
        JSONArray schedules = new JSONArray();
        for (TimeEntry e : entries) schedules.put(e.time);
        String action = editing ? "update" : "add";
        new Thread(() -> {
            try {
                JSONObject r = Api.post("/api/accounts", new JSONObject()
                        .put("action", action).put("name", n).put("slug", s)
                        .put("schedules", schedules));
                runOnUiThread(() -> {
                    if (r.has("error")) {
                        Toast.makeText(this, r.optString("error"), Toast.LENGTH_SHORT).show();
                        return;
                    }
                    Toast.makeText(this, editing ? "已保存" : "已添加 " + n,
                            Toast.LENGTH_SHORT).show();
                    finish();
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "保存失败：" + e.getMessage(),
                        Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void addBorder() {
        View v = new View(this);
        v.setBackgroundColor(Ui.LINE);
        root.addView(v, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(this, 1)));
    }
}
