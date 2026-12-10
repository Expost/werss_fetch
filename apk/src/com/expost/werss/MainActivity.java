package com.expost.werss;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.PopupMenu;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;

public class MainActivity extends Activity {
    private static final int REQ_NOTIFY = 11;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private boolean alive = true;
    private boolean loading = false;

    private ListView list;
    private AccountAdapter adapter;
    private TextView statusView;
    private TextView queueView;
    private TextView alertView;
    private TextView countView;
    private TextView emptyView;
    private String lastSig = "";
    private String lastRunId = null;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Ui.BAR);
        getWindow().setNavigationBarColor(Color.WHITE);
        int flags = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
        if (Build.VERSION.SDK_INT >= 26) flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        getWindow().getDecorView().setSystemUiVisibility(flags);
        build();
        askNotificationPermission();
        ui.post(poll);
    }

    @Override
    protected void onResume() {
        super.onResume();
        startScrapeService(new Intent(this, ScrapeService.class));
        refresh();
    }

    @Override
    protected void onDestroy() {
        alive = false;
        ui.removeCallbacksAndMessages(null);
        super.onDestroy();
    }

    private void startScrapeService(Intent i) {
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(i);
        else startService(i);
    }

    private void askNotificationPermission() {
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, REQ_NOTIFY);
        }
    }

    private void build() {
        LinearLayout root = Ui.vertical(this);
        root.setBackgroundColor(Ui.BG);

        LinearLayout top = Ui.horizontal(this);
        top.setBackgroundColor(Ui.BAR);
        top.setPadding(Ui.dp(this, 16), 0, Ui.dp(this, 4), 0);
        top.setMinimumHeight(Ui.dp(this, 56));

        TextView title = Ui.text(this, "公众号抓取", 18, Ui.TEXT, true);
        title.setGravity(Gravity.CENTER_VERTICAL);
        top.addView(title, Ui.lp(0, Ui.dp(this, 56), 1));

        queueView = Ui.text(this, "队列 0", 12, Ui.MUTED, false);
        top.addView(queueView);

        TextView menu = Ui.text(this, "⋯", 27, Ui.TEXT, false);
        menu.setGravity(Gravity.CENTER);
        menu.setOnClickListener(this::showMenu);
        LinearLayout.LayoutParams mlp = Ui.lp(Ui.dp(this, 48), Ui.dp(this, 56));
        mlp.leftMargin = Ui.dp(this, 6);
        top.addView(menu, mlp);
        root.addView(top);
        addBorder(root);

        statusView = Ui.text(this, "正在启动...", 12, Ui.MUTED, false);
        statusView.setPadding(Ui.dp(this, 16), Ui.dp(this, 7), Ui.dp(this, 16), Ui.dp(this, 7));
        root.addView(statusView);

        alertView = Ui.text(this, "", 13, Color.WHITE, false);
        alertView.setBackgroundColor(Ui.DANGER);
        alertView.setPadding(Ui.dp(this, 16), Ui.dp(this, 10), Ui.dp(this, 16), Ui.dp(this, 10));
        alertView.setVisibility(View.GONE);
        alertView.setOnClickListener(v -> openUrl("http://debugxweb.qq.com/?inspector=true"));
        root.addView(alertView);

        countView = Ui.text(this, "共 0 个公众号", 12, Ui.MUTED, false);
        countView.setBackgroundColor(Color.WHITE);
        countView.setPadding(Ui.dp(this, 16), Ui.dp(this, 8), Ui.dp(this, 16), Ui.dp(this, 8));
        root.addView(countView);
        addBorder(root);

        list = new ListView(this);
        list.setBackgroundColor(Color.WHITE);
        list.setDivider(new ColorDrawable(Ui.LINE));
        list.setDividerHeight(Ui.dp(this, 1));
        adapter = new AccountAdapter();
        list.setAdapter(adapter);
        root.addView(list, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));

        emptyView = Ui.text(this, "还没有公众号\n点左上角 ⋯ 添加", 14, Ui.MUTED, false);
        emptyView.setGravity(Gravity.CENTER);
        emptyView.setVisibility(View.GONE);
        root.addView(emptyView, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
        list.setEmptyView(emptyView);

        setContentView(root);
    }

    private void addBorder(LinearLayout parent) {
        View v = new View(this);
        v.setBackgroundColor(Ui.LINE);
        parent.addView(v, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(this, 1)));
    }

    private final Runnable poll = new Runnable() {
        @Override
        public void run() {
            if (!alive) return;
            refresh();
            ui.postDelayed(this, 3000);
        }
    };

    private void refresh() {
        if (!alive || loading) return;
        loading = true;
        bg(() -> {
            JSONObject s = null;
            try {
                s = Api.get("/api/state");
            } catch (Exception ignored) {
            }
            final JSONObject fs = s;
            ui.post(() -> {
                loading = false;
                if (!alive) return;
                if (fs == null) {
                    statusView.setText("服务未就绪，正在启动...");
                    return;
                }
                applyState(fs);
            });
        });
    }

    private void applyState(JSONObject s) {
        JSONArray rawAccounts = s.optJSONArray("accounts");
        if (rawAccounts == null) rawAccounts = new JSONArray();
        JSONArray accounts = sortAccounts(rawAccounts);
        countView.setText("共 " + accounts.length() + " 个公众号");
        queueView.setText("队列 " + s.optInt("queue", 0));

        JSONObject running = s.optJSONObject("running");
        if (running != null) {
            statusView.setText("● 正在抓取 " + running.optString("title") + " · "
                    + running.optInt("elapsed", 0) + " 秒");
            statusView.setTextColor(Ui.PRIMARY);
        } else {
            JSONObject last = s.optJSONObject("last");
            if (last != null && !last.optString("finished", "").isEmpty()) {
                statusView.setText("空闲 · 上次 " + fmtTime(last.optString("finished")) + " "
                        + last.optString("title"));
            } else {
                statusView.setText("空闲 · 还没抓过");
            }
            statusView.setTextColor(Ui.MUTED);
        }

        JSONObject alert = s.optJSONObject("alert");
        if (alert != null) {
            alertView.setVisibility(View.VISIBLE);
            alertView.setText("⚠ 微信调试通道异常，点此处理");
        } else {
            alertView.setVisibility(View.GONE);
        }

        String sig = accounts.toString();
        if (!sig.equals(lastSig)) {
            lastSig = sig;
            adapter.set(accounts);
        }

        JSONObject last = s.optJSONObject("last");
        if (last != null) {
            String id = last.optString("id", "");
            if (lastRunId == null) lastRunId = id;
            else if (!id.equals(lastRunId)) {
                lastRunId = id;
                if ("完成".equals(last.optString("state"))) {
                    toast("✓ " + last.optString("title") + " " + last.optString("summary", ""));
                }
            }
        }
    }

    private JSONArray sortAccounts(JSONArray input) {
        List<JSONObject> rows = new ArrayList<>();
        for (int i = 0; i < input.length(); i++) {
            JSONObject a = input.optJSONObject(i);
            if (a != null) rows.add(a);
        }
        Collections.sort(rows, new Comparator<JSONObject>() {
            @Override
            public int compare(JSONObject a, JSONObject b) {
                int c = firstSchedule(a).compareTo(firstSchedule(b));
                if (c != 0) return c;
                return a.optString("name", "").compareTo(b.optString("name", ""));
            }
        });
        JSONArray out = new JSONArray();
        for (JSONObject a : rows) out.put(a);
        return out;
    }

    private String firstSchedule(JSONObject a) {
        String best = null;
        JSONArray arr = a.optJSONArray("schedules");
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                String t = arr.optString(i, "").trim();
                if (t.matches("^([01]\\d|2[0-3]):[0-5]\\d$") && (best == null || t.compareTo(best) < 0)) {
                    best = t;
                }
            }
        }
        if (best == null) {
            String raw = a.optString("schedule", "").trim();
            for (String t : raw.split("[\\s/，,]+")) {
                if (t.matches("^([01]\\d|2[0-3]):[0-5]\\d$") && (best == null || t.compareTo(best) < 0)) {
                    best = t;
                }
            }
        }
        return best == null ? "99:99" : best;
    }

    private void showMenu(View anchor) {
        PopupMenu m = new PopupMenu(this, anchor);
        m.getMenu().add(0, 1, 0, "添加公众号");
        m.getMenu().add(0, 2, 1, "设置");
        m.getMenu().add(0, 3, 2, "查看日志");
        m.getMenu().add(0, 4, 3, "重启抓取服务");
        m.getMenu().add(0, 5, 4, "关于");
        m.setOnMenuItemClickListener(item -> {
            switch (item.getItemId()) {
                case 1:
                    startActivity(new Intent(this, AddAccountActivity.class));
                    return true;
                case 2:
                    startActivity(new Intent(this, SettingsActivity.class));
                    return true;
                case 3:
                    startActivity(new Intent(this, LogsActivity.class));
                    return true;
                case 4:
                    confirmRestart();
                    return true;
                case 5:
                    new AlertDialog.Builder(this)
                            .setTitle("werss")
                            .setMessage("公众号抓取\n原生 Android 界面 · 本地 Python 抓取引擎")
                            .setPositiveButton("知道了", null)
                            .show();
                    return true;
            }
            return false;
        });
        m.show();
    }

    private void confirmRestart() {
        new AlertDialog.Builder(this)
                .setTitle("重启抓取服务")
                .setMessage("会短暂停止抓取服务，正在运行的任务会被中断。")
                .setNegativeButton("取消", null)
                .setPositiveButton("重启", (d, w) -> {
                    Intent i = new Intent(this, ScrapeService.class);
                    i.setAction(ScrapeService.ACTION_RESTART);
                    startScrapeService(i);
                    statusView.setText("正在重启服务...");
                    toast("正在重启");
                })
                .show();
    }

    private void runAccount(String name) {
        bg(() -> {
            try {
                Api.post("/api/run", new JSONObject().put("name", name));
                ui.post(() -> toast("已排队：" + name));
            } catch (Exception e) {
                ui.post(() -> toast("排队失败：" + e.getMessage()));
            }
        });
    }

    private void testAccount(String name) {
        bg(() -> {
            try {
                Api.post("/api/test", new JSONObject().put("name", name).put("count", 3));
                ui.post(() -> toast("已排队测试：" + name));
            } catch (Exception e) {
                ui.post(() -> toast("测试失败：" + e.getMessage()));
            }
        });
    }

    private void deleteAccount(String slug, String name) {
        new AlertDialog.Builder(this)
                .setTitle("删除公众号")
                .setMessage("删除「" + name + "」的配置？已抓文章和 RSS 会保留。")
                .setNegativeButton("取消", null)
                .setPositiveButton("删除", (d, w) -> bg(() -> {
                    try {
                        Api.post("/api/accounts", new JSONObject()
                                .put("action", "del").put("slug", slug));
                        ui.post(() -> {
                            toast("已删除 " + name);
                            lastSig = "";
                            refresh();
                        });
                    } catch (Exception e) {
                        ui.post(() -> toast("删除失败：" + e.getMessage()));
                    }
                }))
                .show();
    }

    private void openArticles(String slug, String name) {
        Intent i = new Intent(this, ArticlesActivity.class);
        i.putExtra("slug", slug);
        i.putExtra("name", name);
        startActivity(i);
    }

    private void openEdit(JSONObject a) {
        Intent i = new Intent(this, AddAccountActivity.class);
        i.putExtra("edit", true);
        i.putExtra("name", a.optString("name"));
        i.putExtra("slug", a.optString("slug"));
        i.putExtra("schedules", a.optString("schedule"));
        startActivity(i);
    }

    private void openUrl(String s) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, android.net.Uri.parse(s)));
        } catch (Exception e) {
            toast("无法打开链接");
        }
    }

    private void bg(Runnable r) {
        new Thread(r, "werss-ui").start();
    }

    private void toast(String s) {
        Toast.makeText(this, s == null ? "" : s, Toast.LENGTH_SHORT).show();
    }

    private String fmtTime(String iso) {
        if (iso == null || iso.isEmpty()) return "";
        String s = iso.replace('T', ' ');
        return s.length() > 16 ? s.substring(5, 16) : s;
    }

    private class AccountAdapter extends BaseAdapter {
        private JSONArray data = new JSONArray();

        void set(JSONArray a) {
            data = a;
            notifyDataSetChanged();
        }

        @Override
        public int getCount() {
            return data.length();
        }

        @Override
        public Object getItem(int position) {
            return data.optJSONObject(position);
        }

        @Override
        public long getItemId(int position) {
            return position;
        }

        @Override
        public View getView(int position, View convertView, ViewGroup parent) {
            JSONObject a = data.optJSONObject(position);
            if (a == null) a = new JSONObject();
            final JSONObject account = a;
            String name = a.optString("name");
            String slug = a.optString("slug");
            int fails = a.optInt("fails", 0);

            LinearLayout row = new LinearLayout(MainActivity.this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setBackgroundColor(Color.WHITE);
            row.setMinimumHeight(Ui.dp(MainActivity.this, 86));
            row.setPadding(Ui.dp(MainActivity.this, 16), Ui.dp(MainActivity.this, 8),
                    Ui.dp(MainActivity.this, 6), Ui.dp(MainActivity.this, 8));

            TextView avatar = Ui.text(MainActivity.this,
                    name.isEmpty() ? "?" : name.substring(0, 1), 17, Color.WHITE, true);
            avatar.setGravity(Gravity.CENTER);
            avatar.setBackground(Ui.round(MainActivity.this, Ui.initialColor(slug), 6));
            row.addView(avatar, Ui.lp(Ui.dp(MainActivity.this, 42), Ui.dp(MainActivity.this, 42)));

            LinearLayout mid = Ui.vertical(MainActivity.this);
            LinearLayout.LayoutParams mlp = Ui.lp(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1);
            mlp.leftMargin = Ui.dp(MainActivity.this, 12);
            mlp.rightMargin = Ui.dp(MainActivity.this, 6);
            row.addView(mid, mlp);

            LinearLayout nameRow = Ui.horizontal(MainActivity.this);
            TextView nameView = Ui.text(MainActivity.this, name, 17, Ui.TEXT, true);
            nameRow.addView(nameView);
            if (fails > 0) {
                TextView fail = Ui.text(MainActivity.this, "失败 " + fails + " 次", 11, Ui.DANGER, false);
                LinearLayout.LayoutParams flp = Ui.lp(ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT);
                flp.leftMargin = Ui.dp(MainActivity.this, 6);
                nameRow.addView(fail, flp);
            }
            mid.addView(nameRow);

            String next = fmtTime(a.optString("next_due", ""));
            if (next.isEmpty() || "null".equals(next)) next = "未排期";
            String sched = a.optString("schedule", "");
            TextView meta = Ui.text(MainActivity.this,
                    "抓取 " + (sched.isEmpty() ? "未设置" : sched)
                            + " · 下次 " + next + " · 已存 " + a.optInt("count", 0) + " 篇",
                    12, Ui.MUTED, false);
            meta.setMaxLines(2);
            meta.setPadding(0, Ui.dp(MainActivity.this, 4), 0, 0);
            mid.addView(meta);

            LinearLayout actions = Ui.vertical(MainActivity.this);
            actions.setGravity(Gravity.CENTER_VERTICAL);
            actions.addView(actionRow(
                    Ui.action(MainActivity.this, "抓取", Ui.PRIMARY, v -> runAccount(name)),
                    Ui.action(MainActivity.this, "测试", Ui.LINK, v -> testAccount(name))));
            actions.addView(actionRow(
                    Ui.action(MainActivity.this, "记录", Ui.LINK, v -> openArticles(slug, name)),
                    Ui.action(MainActivity.this, "删除", Ui.DANGER, v -> deleteAccount(slug, name))));
            row.addView(actions, Ui.lp(Ui.dp(MainActivity.this, 116), Ui.dp(MainActivity.this, 70)));
            row.setOnClickListener(v -> openEdit(account));
            return row;
        }

        private LinearLayout actionRow(View left, View right) {
            LinearLayout r = Ui.horizontal(MainActivity.this);
            r.addView(left, Ui.lp(0, Ui.dp(MainActivity.this, 34), 1));
            r.addView(right, Ui.lp(0, Ui.dp(MainActivity.this, 34), 1));
            return r;
        }
    }
}
