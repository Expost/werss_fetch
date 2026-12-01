package com.expost.werss;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

public class ArticlesActivity extends Activity {
    private LinearLayout root;
    private ListView list;
    private TextView countView;
    private TextView emptyView;
    private ArticleAdapter adapter;
    private String slug;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        slug = getIntent().getStringExtra("slug");
        String name = getIntent().getStringExtra("name");
        if (TextUtils.isEmpty(slug)) {
            finish();
            return;
        }
        getWindow().setStatusBarColor(Ui.BAR);
        getWindow().setNavigationBarColor(Color.WHITE);
        int flags = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
        if (Build.VERSION.SDK_INT >= 26) flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        getWindow().getDecorView().setSystemUiVisibility(flags);
        build(name == null ? "文章" : name);
        load();
    }

    private void build(String name) {
        root = Ui.vertical(this);
        root.setBackgroundColor(Ui.BG);
        root.addView(Ui.topBar(this, name, "‹", v -> finish(), null));
        addBorder();

        countView = Ui.text(this, "正在加载...", 12, Ui.MUTED, false);
        countView.setPadding(Ui.dp(this, 16), Ui.dp(this, 7), Ui.dp(this, 16), Ui.dp(this, 7));
        root.addView(countView);

        list = new ListView(this);
        list.setBackgroundColor(Color.WHITE);
        list.setDivider(new ColorDrawable(Ui.LINE));
        list.setDividerHeight(Ui.dp(this, 1));
        adapter = new ArticleAdapter();
        list.setAdapter(adapter);
        root.addView(list, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));

        emptyView = Ui.text(this, "还没有文章", 14, Ui.MUTED, false);
        emptyView.setGravity(Gravity.CENTER);
        root.addView(emptyView, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
        list.setEmptyView(emptyView);
        setContentView(root);
    }

    private void addBorder() {
        View v = new View(this);
        v.setBackgroundColor(Ui.LINE);
        root.addView(v, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(this, 1)));
    }

    private void load() {
        new Thread(() -> {
            JSONArray arr = null;
            String error = null;
            try {
                JSONObject o = Api.get("/api/articles?slug=" + Api.enc(slug));
                arr = o.optJSONArray("articles");
            } catch (Exception e) {
                error = e.getMessage();
            }
            final JSONArray finalized = arr == null ? new JSONArray() : arr;
            final String fe = error;
            runOnUiThread(() -> {
                if (fe != null) {
                    countView.setText("加载失败：" + fe);
                    return;
                }
                adapter.set(finalized);
                countView.setText("共 " + finalized.length() + " 篇 · 点按打开链接，长按复制 URL");
            });
        }).start();
    }

    private void open(String url) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (Exception e) {
            Toast.makeText(this, "无法打开链接", Toast.LENGTH_SHORT).show();
        }
    }

    private void more(String url) {
        new AlertDialog.Builder(this)
                .setTitle("文章链接")
                .setMessage(url)
                .setNegativeButton("关闭", null)
                .setNeutralButton("复制", (d, w) -> copy(url))
                .setPositiveButton("打开", (d, w) -> open(url))
                .show();
    }

    private void copy(String url) {
        ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        if (cm != null) cm.setPrimaryClip(ClipData.newPlainText("url", url));
        Toast.makeText(this, "已复制链接", Toast.LENGTH_SHORT).show();
    }

    private class ArticleAdapter extends BaseAdapter {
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
            String url = a.optString("url", "");
            String title = a.optString("title", "");

            LinearLayout row = Ui.vertical(ArticlesActivity.this);
            row.setBackgroundColor(Color.WHITE);
            row.setPadding(Ui.dp(ArticlesActivity.this, 16), Ui.dp(ArticlesActivity.this, 12),
                    Ui.dp(ArticlesActivity.this, 16), Ui.dp(ArticlesActivity.this, 12));
            row.setOnClickListener(v -> {
                if (!url.isEmpty()) open(url);
            });
            row.setOnLongClickListener(v -> {
                if (!url.isEmpty()) more(url);
                return true;
            });

            TextView titleView = Ui.text(ArticlesActivity.this, title, 16, Ui.TEXT, false);
            titleView.setMaxLines(2);
            titleView.setEllipsize(TextUtils.TruncateAt.END);
            titleView.setLineSpacing(Ui.dp(ArticlesActivity.this, 2), 1f);
            row.addView(titleView);

            String publish = a.optString("time", "");
            String fetched = a.optString("fetched_at", "");
            if (fetched.isEmpty()) fetched = "-";
            TextView meta = Ui.text(ArticlesActivity.this,
                    "发布 " + (publish.isEmpty() ? "-" : publish) + " · 抓取 " + fetched,
                    12, Ui.MUTED, false);
            meta.setPadding(0, Ui.dp(ArticlesActivity.this, 5), 0, 0);
            row.addView(meta);

            TextView link = Ui.text(ArticlesActivity.this, url, 11, Ui.LINK, false);
            link.setSingleLine(true);
            link.setEllipsize(TextUtils.TruncateAt.MIDDLE);
            link.setPadding(0, Ui.dp(ArticlesActivity.this, 4), 0, 0);
            link.setOnClickListener(v -> open(url));
            link.setOnLongClickListener(v -> {
                more(url);
                return true;
            });
            row.addView(link);
            return row;
        }
    }
}
