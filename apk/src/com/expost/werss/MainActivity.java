package com.expost.werss;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;

public class MainActivity extends Activity {
    private static final int PORT = ScrapeService.PORT;

    private static final int BG = Color.rgb(15, 17, 21);
    private static final int CARD = Color.rgb(24, 27, 34);
    private static final int INPUT = Color.rgb(18, 21, 27);
    private static final int LINE = Color.rgb(34, 39, 51);
    private static final int TEXT = Color.rgb(230, 230, 230);
    private static final int MUTED = Color.rgb(139, 147, 161);
    private static final int PRIMARY = Color.rgb(47, 109, 246);
    private static final int DANGER_BG = Color.rgb(58, 34, 48);
    private static final int DANGER_FG = Color.rgb(255, 155, 176);
    private static final int OK = Color.rgb(61, 220, 132);

    private final Handler ui = new Handler(Looper.getMainLooper());
    private boolean alive = true;
    private ScrollView scroll;
    private LinearLayout content;
    private LinearLayout accountsBox;
    private LinearLayout alertBox;
    private LinearLayout jobBox;
    private LinearLayout runsBox;
    private TextView devView;
    private TextView queueView;
    private TextView statusView;
    private TextView subView;
    private TextView jobTitle;
    private TextView jobText;
    private TextView logView;
    private TextView pstat;
    private TextView sstat;
    private EditText nameInput;
    private EditText slugInput;
    private EditText scheduleInput;
    private EditText testName;
    private EditText testCount;
    private EditText pubUrl;
    private EditText pubToken;
    private CheckBox pubEnabled;
    private CheckBox fullText;
    private String activeJob = "";
    private String lan = "";
    private int port = PORT;
    private boolean stateBusy = false;
    private boolean runBusy = false;
    private boolean logBusy = false;
    private boolean formsLoaded = false;
    private boolean formsLoading = false;
    private boolean serverReady = false;
    private String lastRunId = null;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(BG);
        getWindow().setNavigationBarColor(BG);
        buildUi();
        startService(new Intent(this, ScrapeService.class));
        ui.post(stateTick);
        ui.post(logTick);
        ui.postDelayed(runTick, 2000);
    }

    @Override
    protected void onDestroy() {
        alive = false;
        ui.removeCallbacksAndMessages(null);
        super.onDestroy();
    }

    // ---------------- UI ----------------

    private void buildUi() {
        scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(BG);
        scroll.setFitsSystemWindows(true);

        content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(12), dp(12), dp(12), dp(40));
        scroll.addView(content, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        setContentView(scroll);

        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        devView = text("● 启动中", 15, TEXT, true);
        queueView = text("队列 0", 13, MUTED, false);
        header.addView(devView, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        header.addView(queueView, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        Button restart = button("重启", Color.rgb(42, 48, 64), MUTED, v -> restartService());
        LinearLayout.LayoutParams rlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        rlp.leftMargin = dp(10);
        header.addView(restart, rlp);
        add(header, 0);

        statusView = text("正在启动...\n首次启动会解压内置运行时，约 1 分钟。", 13, TEXT, false);
        statusView.setLineSpacing(dp(2), 1f);
        add(statusView, 8);

        subView = text("", 12, MUTED, false);
        add(subView, 2);

        alertBox = new LinearLayout(this);
        alertBox.setOrientation(LinearLayout.VERTICAL);
        alertBox.setVisibility(View.GONE);
        add(alertBox, 8);

        add(section("公众号"), 18);
        accountsBox = new LinearLayout(this);
        accountsBox.setOrientation(LinearLayout.VERTICAL);
        add(accountsBox, 0);

        add(section("添加"), 18);
        nameInput = input("公众号名称（例如 果壳）", "", InputType.TYPE_CLASS_TEXT);
        add(nameInput, 8);
        slugInput = input("slug（英文，例如 guoke）", "", InputType.TYPE_CLASS_TEXT);
        add(slugInput, 8);
        scheduleInput = input("每日时间，例如 09:30", "09:30", InputType.TYPE_CLASS_TEXT);
        add(scheduleInput, 8);
        add(button("添加公众号", PRIMARY, Color.WHITE, v -> addAccount()), 4);

        add(section("测试抓取"), 18);
        testName = input("公众号名称", "", InputType.TYPE_CLASS_TEXT);
        add(testName, 8);
        testCount = input("抓取条数（1~20）", "3", InputType.TYPE_CLASS_NUMBER);
        add(testCount, 8);
        add(button("开始测试", PRIMARY, Color.WHITE, v -> doTest()), 4);

        jobBox = new LinearLayout(this);
        jobBox.setOrientation(LinearLayout.VERTICAL);
        jobBox.setBackground(round(CARD, 12));
        jobBox.setPadding(dp(12), dp(10), dp(12), dp(10));
        jobBox.setVisibility(View.GONE);
        jobTitle = text("任务", 13, TEXT, true);
        jobBox.addView(jobTitle);
        jobText = text("", 11, MUTED, false);
        jobText.setTypeface(Typeface.MONOSPACE);
        jobText.setTextIsSelectable(true);
        jobText.setMaxLines(18);
        jobText.setEllipsize(TextUtils.TruncateAt.END);
        jobText.setPadding(0, dp(6), 0, 0);
        jobBox.addView(jobText);
        add(jobBox, 10);

        add(section("发布到网站"), 18);
        pubUrl = input("https://你的-worker.workers.dev/api/feeds", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        add(pubUrl, 8);
        pubToken = input("上传 token（留空则不修改）", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        add(pubToken, 8);
        pubEnabled = check("启用发布");
        add(pubEnabled, 4);
        add(button("保存发布设置", PRIMARY, Color.WHITE, v -> savePublish()), 4);
        pstat = text("", 12, MUTED, false);
        add(pstat, 6);

        add(section("抓取设置"), 18);
        fullText = check("保存文章全文到 RSS（关闭后新文章不再存正文）");
        add(fullText, 4);
        add(button("保存抓取设置", PRIMARY, Color.WHITE, v -> saveSettings()), 4);
        sstat = text("", 12, MUTED, false);
        add(sstat, 6);

        add(section("抓取记录"), 18);
        runsBox = new LinearLayout(this);
        runsBox.setOrientation(LinearLayout.VERTICAL);
        runsBox.setBackground(round(CARD, 12));
        runsBox.setPadding(dp(12), dp(6), dp(12), dp(6));
        runsBox.addView(text("还没有抓取记录", 12, MUTED, false));
        add(runsBox, 0);

        add(section("系统日志"), 18);
        logView = text("", 11, MUTED, false);
        logView.setTypeface(Typeface.MONOSPACE);
        logView.setTextIsSelectable(true);
        logView.setPadding(dp(10), dp(8), dp(10), dp(8));
        ScrollView logScroll = new ScrollView(this);
        logScroll.setBackground(round(INPUT, 8));
        logScroll.addView(logView);
        addFixed(logScroll, dp(230));
    }

    private TextView section(String s) {
        TextView t = text(s, 13, MUTED, true);
        t.setLetterSpacing(0.08f);
        return t;
    }

    private TextView text(String s, float sp, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s == null ? "" : s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        return t;
    }

    private EditText input(String hint, String value, int type) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setText(value);
        e.setSingleLine(true);
        e.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        e.setTextColor(TEXT);
        e.setHintTextColor(MUTED);
        e.setInputType(type);
        e.setBackground(round(INPUT, 8));
        e.setPadding(dp(12), dp(8), dp(12), dp(8));
        return e;
    }

    private CheckBox check(String s) {
        CheckBox c = new CheckBox(this);
        c.setText(s);
        c.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        c.setTextColor(MUTED);
        c.setPadding(0, dp(2), 0, dp(2));
        return c;
    }

    private Button button(String label, int bg, int fg, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        b.setTextColor(fg);
        b.setBackground(round(bg, 8));
        b.setMinHeight(0);
        b.setMinimumHeight(0);
        b.setPadding(dp(8), dp(9), dp(8), dp(9));
        b.setOnClickListener(l);
        return b;
    }

    private void add(View v, int topMargin) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(topMargin);
        content.addView(v, lp);
    }

    private void addFixed(View v, int height) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, height);
        content.addView(v, lp);
    }

    private LinearLayout card() {
        LinearLayout c = new LinearLayout(this);
        c.setOrientation(LinearLayout.VERTICAL);
        c.setBackground(round(CARD, 12));
        c.setPadding(dp(12), dp(12), dp(12), dp(12));
        return c;
    }

    private GradientDrawable round(int color, int radiusDp) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(radiusDp));
        return d;
    }

    private int dp(float n) {
        return (int) (n * getResources().getDisplayMetrics().density + 0.5f);
    }

    private void divider(LinearLayout parent) {
        View v = new View(this);
        v.setBackgroundColor(LINE);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 1);
        parent.addView(v, lp);
    }

    // ---------------- state ----------------

    private final Runnable stateTick = new Runnable() {
        @Override
        public void run() {
            if (!alive) return;
            refreshState();
            ui.postDelayed(this, 3000);
        }
    };

    private final Runnable logTick = new Runnable() {
        @Override
        public void run() {
            if (!alive) return;
            refreshLogs();
            ui.postDelayed(this, 5000);
        }
    };

    private final Runnable runTick = new Runnable() {
        @Override
        public void run() {
            if (!alive) return;
            refreshRuns();
            ui.postDelayed(this, 20000);
        }
    };

    private void refreshState() {
        if (!alive || stateBusy) return;
        stateBusy = true;
        bg(() -> {
            JSONObject s = null;
            try {
                s = getJson("/api/state");
            } catch (Exception ignored) {
            }
            final JSONObject fs = s;
            ui.post(() -> {
                stateBusy = false;
                if (!alive) return;
                if (fs != null) {
                    serverReady = true;
                    applyState(fs);
                } else {
                    if (!serverReady) statusView.setText(bootStatus());
                }
            });
        });
    }

    private void applyState(JSONObject s) {
        JSONArray accounts = s.optJSONArray("accounts");
        if (accounts == null) accounts = new JSONArray();
        lan = s.optString("lan", "");
        port = s.optInt("port", PORT);

        String device = s.optString("device", "");
        int slash = device.lastIndexOf('/');
        if (slash >= 0) device = device.substring(slash + 1);
        if (device.contains("com.expost.werss") || device.equals(".MainActivity")) {
            device = "本机";
        }
        if (device.isEmpty()) device = "未知";
        boolean busy = s.optInt("queue", 0) > 0 || s.optJSONObject("running") != null;
        devView.setText("● " + device);
        devView.setTextColor(s.optJSONObject("alert") != null ? DANGER_FG
                : (busy ? Color.rgb(255, 176, 32) : OK));
        queueView.setText("队列 " + s.optInt("queue", 0));

        JSONObject running = s.optJSONObject("running");
        if (running != null) {
            statusView.setText("正在抓取 " + running.optString("title") + " · "
                    + running.optInt("elapsed", 0) + " 秒（请勿操作手机）");
        } else {
            JSONObject last = s.optJSONObject("last");
            if (last != null && !last.optString("finished", "").isEmpty()) {
                statusView.setText("空闲 · 上次 " + fmtTime(last.optString("finished")) + " "
                        + last.optString("title") + " "
                        + last.optString("summary", last.optString("state")));
            } else {
                statusView.setText("空闲 · 还没抓过");
            }
        }
        subView.setText(lan.isEmpty() ? "" : "订阅地址 http://" + lan + ":" + port + "/feed/");

        renderAlert(s.optJSONObject("alert"));
        renderAccounts(accounts);
        maybeToast(s.optJSONObject("last"));
        if (!formsLoaded) loadForms();
    }

    private String bootStatus() {
        File f = new File(getFilesDir(), "status.txt");
        if (!f.isFile()) return "正在启动...";
        try (InputStream in = new FileInputStream(f)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] b = new byte[4096];
            int n;
            while ((n = in.read(b)) > 0) out.write(b, 0, n);
            return out.toString("UTF-8");
        } catch (Exception e) {
            return "正在启动...";
        }
    }

    private void renderAlert(JSONObject alert) {
        alertBox.removeAllViews();
        if (alert == null) {
            alertBox.setVisibility(View.GONE);
            return;
        }
        alertBox.setVisibility(View.VISIBLE);
        alertBox.setBackground(round(Color.rgb(74, 22, 32), 12));
        alertBox.setPadding(dp(12), dp(12), dp(12), dp(12));
        TextView title = text("⚠ 抓取通道异常", 14, Color.WHITE, true);
        alertBox.addView(title);
        TextView msg = text(alert.optString("message", ""), 13, Color.rgb(255, 219, 226), false);
        msg.setPadding(0, dp(4), 0, 0);
        alertBox.addView(msg);
        String since = fmtTime(alert.optString("since", ""));
        if (!since.isEmpty()) {
            TextView meta = text("首次发现 " + since + " · " + alert.optString("slug", ""),
                    12, Color.rgb(255, 179, 192), false);
            meta.setPadding(0, dp(4), 0, 0);
            alertBox.addView(meta);
        }
        Button open = button("打开调试页", Color.rgb(111, 31, 46), Color.WHITE,
                v -> openUrl("http://debugxweb.qq.com/?inspector=true"));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(8);
        alertBox.addView(open, lp);
    }

    private void renderAccounts(JSONArray accounts) {
        accountsBox.removeAllViews();
        if (accounts.length() == 0) {
            TextView empty = text("还没有公众号，先在下面添加一个", 13, MUTED, false);
            empty.setBackground(round(CARD, 12));
            empty.setPadding(dp(12), dp(14), dp(12), dp(14));
            accountsBox.addView(empty);
            return;
        }
        for (int i = 0; i < accounts.length(); i++) {
            JSONObject a = accounts.optJSONObject(i);
            if (a == null) continue;
            LinearLayout c = card();
            LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            clp.bottomMargin = dp(8);
            accountsBox.addView(c, clp);
            String name = a.optString("name");
            String slug = a.optString("slug");
            int fails = a.optInt("fails", 0);

            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            TextView nameView = text(name, 16, TEXT, true);
            nameView.setLayoutParams(new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1));
            row.addView(nameView);
            if (fails > 0) {
                TextView fail = text("失败 " + fails + " 次", 11, DANGER_FG, false);
                fail.setBackground(round(Color.rgb(111, 31, 46), 6));
                fail.setPadding(dp(6), dp(1), dp(6), dp(1));
                row.addView(fail);
            }
            TextView schedule = text(a.optString("schedule"), 13, MUTED, false);
            LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            slp.leftMargin = dp(8);
            row.addView(schedule, slp);
            c.addView(row);

            String next = fmtTime(a.optString("next_due", ""));
            if (next.isEmpty()) next = "未排期";
            TextView meta = text("下次 " + next + " · 已存 " + a.optInt("count", 0) + " 篇",
                    12, MUTED, false);
            meta.setPadding(0, dp(4), 0, 0);
            c.addView(meta);

            TextView rss = text("rss", 12, Color.rgb(110, 168, 255), false);
            rss.setPadding(0, dp(4), 0, dp(6));
            rss.setOnClickListener(v -> openFeed(slug));
            c.addView(rss);

            LinearLayout btns = new LinearLayout(this);
            btns.setOrientation(LinearLayout.HORIZONTAL);
            Button run = button("立刻抓取", PRIMARY, Color.WHITE, v -> runAccount(name));
            Button test = button("测试", Color.rgb(42, 48, 64), TEXT, v -> doTest(name));
            Button recs = button("记录", Color.rgb(42, 48, 64), TEXT, v -> showArticles(slug, name));
            Button del = button("删除", DANGER_BG, DANGER_FG, v -> confirmDelete(slug, name));
            btns.addView(run, weight(1, 0));
            btns.addView(test, weight(1, 5));
            btns.addView(recs, weight(1, 5));
            btns.addView(del, weight(1, 5));
            c.addView(btns);
        }
    }

    private LinearLayout.LayoutParams weight(int w, int rightMargin) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, w);
        if (rightMargin > 0) lp.rightMargin = dp(rightMargin);
        return lp;
    }

    private void confirmDelete(String slug, String name) {
        new AlertDialog.Builder(this)
                .setTitle("删除公众号")
                .setMessage("删除「" + name + "」的配置？已经抓到的文章和 rss 会保留。")
                .setNegativeButton("取消", null)
                .setPositiveButton("删除", (d, w) -> bg(() -> {
                    try {
                        postJson("/api/accounts", new JSONObject()
                                .put("action", "del").put("slug", slug));
                        ui.post(() -> {
                            toast("已删除 " + name);
                            refreshState();
                        });
                    } catch (Exception e) {
                        ui.post(() -> toast("删除失败：" + e.getMessage()));
                    }
                }))
                .show();
    }

    private void showArticles(String slug, String name) {
        bg(() -> {
            JSONArray arr = null;
            String error = null;
            try {
                JSONObject o = getJson("/api/articles?slug=" + url(slug));
                arr = o.optJSONArray("articles");
            } catch (Exception e) {
                error = e.getMessage();
            }
            final JSONArray fa = arr;
            final String fe = error;
            ui.post(() -> {
                if (fe != null) {
                    toast("读取文章失败：" + fe);
                    return;
                }
                LinearLayout list = new LinearLayout(this);
                list.setOrientation(LinearLayout.VERTICAL);
                list.setPadding(dp(16), dp(8), dp(16), dp(8));
                if (fa == null || fa.length() == 0) {
                    list.addView(text("还没有文章", 13, MUTED, false));
                } else {
                    for (int i = 0; i < fa.length(); i++) {
                        JSONObject a = fa.optJSONObject(i);
                        if (a == null) continue;
                        TextView title = text(a.optString("title"), 14,
                                Color.rgb(110, 168, 255), false);
                        title.setPadding(0, dp(6), 0, dp(2));
                        final String link = a.optString("url", "");
                        title.setOnClickListener(v -> {
                            if (!link.isEmpty()) openUrl(link);
                        });
                        list.addView(title);
                        TextView meta = text(a.optString("time", ""), 11, MUTED, false);
                        meta.setPadding(0, 0, 0, dp(4));
                        list.addView(meta);
                        if (i < fa.length() - 1) divider(list);
                    }
                }
                ScrollView sv = new ScrollView(this);
                sv.addView(list);
                new AlertDialog.Builder(this)
                        .setTitle(name + " · 文章")
                        .setView(sv)
                        .setNegativeButton("关闭", null)
                        .show();
            });
        });
    }

    private void openFeed(String slug) {
        String host = lan.isEmpty() ? "127.0.0.1" : lan;
        openUrl("http://" + host + ":" + port + "/feed/" + slug + ".xml");
    }

    // ---------------- forms ----------------

    private void loadForms() {
        if (formsLoaded || formsLoading) return;
        formsLoading = true;
        bg(() -> {
            JSONObject pub = null;
            JSONObject set = null;
            try {
                pub = getJson("/api/publish");
                set = getJson("/api/settings");
            } catch (Exception ignored) {
            }
            final JSONObject fp = pub;
            final JSONObject fs = set;
            ui.post(() -> {
                formsLoading = false;
                if (!alive || fp == null || fs == null) return;
                formsLoaded = true;
                pubUrl.setText(fp.optString("url", ""));
                pubEnabled.setChecked(fp.optBoolean("enabled", false));
                pstat.setText("模式 " + fp.optString("mode", "http") + " · "
                        + (fp.optBoolean("has_token", false) ? "已保存 token" : "未保存 token"));
                fullText.setChecked(fs.optBoolean("fetch_full_text", true));
                sstat.setText(fullText.isChecked() ? "保存全文" : "只存标题/时间/链接");
            });
        });
    }

    private void addAccount() {
        String name = nameInput.getText().toString().trim();
        String slug = slugInput.getText().toString().trim();
        String schedule = scheduleInput.getText().toString().trim();
        if (name.isEmpty() || slug.isEmpty()) {
            toast("名称和 slug 都要填");
            return;
        }
        bg(() -> {
            try {
                JSONObject body = new JSONObject().put("action", "add")
                        .put("name", name).put("slug", slug)
                        .put("schedule", schedule.isEmpty() ? "09:30" : schedule);
                JSONObject r = postJson("/api/accounts", body);
                ui.post(() -> {
                    if (r.has("error")) {
                        toast(r.optString("error"));
                        return;
                    }
                    nameInput.setText("");
                    slugInput.setText("");
                    toast("已添加 " + name);
                    refreshState();
                });
            } catch (Exception e) {
                ui.post(() -> toast("添加失败：" + e.getMessage()));
            }
        });
    }

    private void doTest() {
        String name = testName.getText().toString().trim();
        if (name.isEmpty()) {
            toast("填个公众号名");
            return;
        }
        doTest(name);
    }

    private void doTest(String name) {
        int count;
        try {
            count = Integer.parseInt(testCount.getText().toString().trim());
        } catch (Exception e) {
            count = 3;
        }
        count = Math.max(1, Math.min(20, count));
        final int c = count;
        bg(() -> {
            try {
                JSONObject r = postJson("/api/test", new JSONObject()
                        .put("name", name).put("count", c));
                ui.post(() -> {
                    if (r.has("error")) {
                        toast(r.optString("error"));
                        return;
                    }
                    startJob(r.optString("job"), "测试 " + name);
                });
            } catch (Exception e) {
                ui.post(() -> toast("测试失败：" + e.getMessage()));
            }
        });
    }

    private void runAccount(String name) {
        bg(() -> {
            try {
                JSONObject r = postJson("/api/run", new JSONObject().put("name", name));
                ui.post(() -> {
                    if (r.has("error")) {
                        toast(r.optString("error"));
                        return;
                    }
                    startJob(r.optString("job"), name);
                });
            } catch (Exception e) {
                ui.post(() -> toast("排队失败：" + e.getMessage()));
            }
        });
    }

    private void savePublish() {
        String url = pubUrl.getText().toString().trim();
        String token = pubToken.getText().toString().trim();
        boolean enabled = pubEnabled.isChecked();
        bg(() -> {
            try {
                JSONObject body = new JSONObject().put("url", url)
                        .put("token", token).put("enabled", enabled);
                JSONObject r = postJson("/api/publish", body);
                ui.post(() -> {
                    if (r.has("error")) {
                        toast(r.optString("error"));
                        return;
                    }
                    pubToken.setText("");
                    toast("发布设置已保存");
                    formsLoaded = false;
                    loadForms();
                });
            } catch (Exception e) {
                ui.post(() -> toast("保存失败：" + e.getMessage()));
            }
        });
    }

    private void saveSettings() {
        boolean full = fullText.isChecked();
        bg(() -> {
            try {
                JSONObject r = postJson("/api/settings",
                        new JSONObject().put("fetch_full_text", full));
                ui.post(() -> {
                    if (r.has("error")) {
                        toast(r.optString("error"));
                        return;
                    }
                    sstat.setText(full ? "保存全文" : "只存标题/时间/链接");
                    toast("抓取设置已保存");
                });
            } catch (Exception e) {
                ui.post(() -> toast("保存失败：" + e.getMessage()));
            }
        });
    }

    // ---------------- jobs / runs / logs ----------------

    private void startJob(String id, String title) {
        if (id == null || id.isEmpty()) return;
        activeJob = id;
        jobBox.setVisibility(View.VISIBLE);
        jobTitle.setText("任务 · " + title);
        jobText.setText("已排队…");
        pollJob(id);
        toast("已排队：" + title);
    }

    private void pollJob(String id) {
        bg(() -> {
            JSONObject j = null;
            try {
                j = getJson("/api/job?id=" + url(id));
            } catch (Exception ignored) {
            }
            final JSONObject fj = j;
            ui.post(() -> {
                if (!alive || !id.equals(activeJob)) return;
                if (fj == null) {
                    jobText.setText("读取任务失败");
                    activeJob = "";
                    return;
                }
                renderJob(fj);
                String state = fj.optString("state", "");
                boolean done = state.equals("完成") || state.equals("失败");
                if (done) {
                    activeJob = "";
                    refreshState();
                    refreshRuns();
                    toast(fj.optString("title", "") + " · " + state);
                } else {
                    ui.postDelayed(() -> pollJob(id), 1800);
                }
            });
        });
    }

    private void renderJob(JSONObject j) {
        StringBuilder sb = new StringBuilder();
        sb.append('[').append(j.optString("state", "")).append("] ")
                .append(j.optString("title", "")).append('\n');
        JSONArray logs = j.optJSONArray("logs");
        if (logs != null) {
            for (int i = 0; i < logs.length(); i++) sb.append(logs.optString(i)).append('\n');
        }
        Object result = j.opt("result");
        if (result instanceof JSONArray) {
            JSONArray arr = (JSONArray) result;
            sb.append('\n');
            for (int i = 0; i < arr.length(); i++) {
                JSONObject r = arr.optJSONObject(i);
                if (r == null) continue;
                sb.append(i + 1).append(". ").append(r.optString("time", ""))
                        .append("  ").append(r.optString("title", "")).append('\n')
                        .append("   ").append(r.optString("url", "")).append('\n');
            }
        } else if (result instanceof JSONObject && result != JSONObject.NULL) {
            sb.append('\n').append(result.toString());
        }
        jobText.setText(sb.toString());
    }

    private void refreshRuns() {
        if (!alive || runBusy) return;
        runBusy = true;
        bg(() -> {
            JSONArray runs = null;
            try {
                JSONObject o = getJson("/api/runs?limit=30");
                runs = o.optJSONArray("runs");
            } catch (Exception ignored) {
            }
            final JSONArray fr = runs;
            ui.post(() -> {
                runBusy = false;
                if (!alive || fr == null) return;
                renderRuns(fr);
            });
        });
    }

    private void renderRuns(JSONArray runs) {
        runsBox.removeAllViews();
        if (runs.length() == 0) {
            runsBox.addView(text("还没有抓取记录", 12, MUTED, false));
            return;
        }
        for (int i = 0; i < runs.length(); i++) {
            JSONObject r = runs.optJSONObject(i);
            if (r == null) continue;
            String id = r.optString("id");
            boolean bad = "失败".equals(r.optString("state"));
            String title = r.optString("title") + ("test".equals(r.optString("kind")) ? "（测试）" : "");
            String head = fmtTime(r.optString("finished", r.optString("started")))
                    + " · " + title;
            TextView row = text(head, 12, bad ? DANGER_FG : TEXT, false);
            row.setPadding(0, dp(8), 0, dp(2));
            row.setOnClickListener(v -> showRun(id));
            runsBox.addView(row);
            TextView summary = text(r.optString("summary", r.optString("state")) + " ›",
                    11, MUTED, false);
            summary.setPadding(0, 0, 0, dp(8));
            summary.setOnClickListener(v -> showRun(id));
            runsBox.addView(summary);
            if (i < runs.length() - 1) divider(runsBox);
        }
    }

    private void showRun(String id) {
        bg(() -> {
            try {
                JSONObject r = getJson("/api/runs?id=" + url(id));
                JSONArray logs = r.optJSONArray("logs");
                StringBuilder sb = new StringBuilder();
                sb.append(r.optString("title", "")).append('\n')
                        .append(r.optString("summary", r.optString("state", ""))).append("\n\n");
                if (logs != null) {
                    for (int i = 0; i < logs.length(); i++) sb.append(logs.optString(i)).append('\n');
                }
                showTextDialog("抓取详情", sb.toString());
            } catch (Exception e) {
                ui.post(() -> toast("读取记录失败：" + e.getMessage()));
            }
        });
    }

    private void showTextDialog(String title, String body) {
        ui.post(() -> {
            TextView t = text(body, 11, TEXT, false);
            t.setTypeface(Typeface.MONOSPACE);
            t.setTextIsSelectable(true);
            t.setPadding(dp(16), dp(8), dp(16), dp(8));
            ScrollView sv = new ScrollView(this);
            sv.addView(t);
            new AlertDialog.Builder(this)
                    .setTitle(title)
                    .setView(sv)
                    .setNegativeButton("关闭", null)
                    .show();
        });
    }

    private void refreshLogs() {
        if (!alive || logBusy) return;
        logBusy = true;
        bg(() -> {
            String body = null;
            try {
                JSONObject o = getJson("/api/log");
                JSONArray lines = o.optJSONArray("lines");
                if (lines != null) {
                    StringBuilder sb = new StringBuilder();
                    for (int i = 0; i < lines.length(); i++) sb.append(lines.optString(i)).append('\n');
                    body = sb.toString();
                }
            } catch (Exception ignored) {
            }
            final String fb = body;
            ui.post(() -> {
                logBusy = false;
                if (!alive || fb == null) return;
                logView.setText(fb);
            });
        });
    }

    private void maybeToast(JSONObject last) {
        if (last == null) return;
        String id = last.optString("id", "");
        if (id.isEmpty()) return;
        if (lastRunId == null) {
            lastRunId = id;
            return;
        }
        if (id.equals(lastRunId)) return;
        lastRunId = id;
        boolean ok = "完成".equals(last.optString("state"));
        toast((ok ? "✓ " : "✗ ") + last.optString("title") + " "
                + last.optString("summary", last.optString("state")));
        refreshRuns();
    }

    // ---------------- HTTP ----------------

    private JSONObject getJson(String path) throws Exception {
        return request("GET", path, null);
    }

    private JSONObject postJson(String path, JSONObject body) throws Exception {
        return request("POST", path, body);
    }

    private JSONObject request(String method, String path, JSONObject body) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(
                "http://127.0.0.1:" + port + path).openConnection();
        c.setRequestMethod(method);
        c.setConnectTimeout(2500);
        c.setReadTimeout(6000);
        c.setRequestProperty("Accept", "application/json");
        if (body != null) {
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            byte[] data = body.toString().getBytes(StandardCharsets.UTF_8);
            c.setFixedLengthStreamingMode(data.length);
            try (OutputStream out = c.getOutputStream()) {
                out.write(data);
            }
        }
        int code = c.getResponseCode();
        InputStream in = code >= 400 ? c.getErrorStream() : c.getInputStream();
        String text = "";
        if (in != null) {
            try (InputStream is = in; ByteArrayOutputStream out = new ByteArrayOutputStream()) {
                byte[] buf = new byte[4096];
                int n;
                while ((n = is.read(buf)) > 0) out.write(buf, 0, n);
                text = out.toString("UTF-8");
            }
        }
        c.disconnect();
        if (text.isEmpty()) text = "{}";
        JSONObject o = new JSONObject(text);
        if (code >= 400) throw new Exception(o.optString("error", "HTTP " + code));
        return o;
    }

    private void bg(Runnable r) {
        new Thread(r, "werss-ui").start();
    }

    private String url(String s) throws Exception {
        return URLEncoder.encode(s, "UTF-8");
    }

    private void openUrl(String s) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(s)));
        } catch (Exception e) {
            toast("无法打开链接");
        }
    }

    private void restartService() {
        serverReady = false;
        formsLoaded = false;
        statusView.setText("正在重启服务...");
        Intent i = new Intent(this, ScrapeService.class);
        i.setAction(ScrapeService.ACTION_RESTART);
        startService(i);
        toast("正在重启服务");
        ui.postDelayed(this::refreshState, 2500);
    }

    private void toast(String s) {
        Toast.makeText(this, s == null ? "" : s, Toast.LENGTH_SHORT).show();
    }

    private String fmtTime(String iso) {
        if (iso == null || iso.isEmpty()) return "";
        String s = iso.replace('T', ' ');
        return s.length() > 16 ? s.substring(5, 16) : s;
    }
}
