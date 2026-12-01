package com.expost.werss;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

public class MainActivity extends Activity {
    private static final int PORT = 18765;
    private WebView web;
    private TextView status;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private boolean loaded = false;
    private volatile boolean checking = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.WHITE);

        status = new TextView(this);
        status.setTextSize(13);
        status.setPadding(18, 24, 18, 10);
        status.setText("正在启动...\n首次启动会解压内置运行时，约 1 分钟。");
        root.addView(status, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        Button btn = new Button(this);
        btn.setText("重启服务");
        btn.setOnClickListener(v -> {
            loaded = false;
            startService(new Intent(this, ScrapeService.class));
        });
        root.addView(btn, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        web.setWebViewClient(new WebViewClient());
        root.addView(web, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        setContentView(root);

        startService(new Intent(this, ScrapeService.class));
        poll();
    }

    private void poll() {
        handler.postDelayed(() -> {
            String s = readStatus();
            if (!TextUtils.isEmpty(s) && !s.equals(status.getText().toString())) status.setText(s);
            if (!loaded && !checking) {
                checking = true;
                new Thread(() -> {
                    boolean ok = httpOk();
                    handler.post(() -> {
                        checking = false;
                        if (ok && !loaded) {
                            loaded = true;
                            web.loadUrl("http://127.0.0.1:" + PORT + "/");
                            status.setText("运行中 · http://127.0.0.1:" + PORT);
                        }
                        poll();
                    });
                }).start();
                return;
            }
            poll();
        }, 1000);
    }

    private String readStatus() {
        File f = new File(getFilesDir(), "status.txt");
        if (!f.isFile()) return "";
        try (InputStream in = new FileInputStream(f)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] b = new byte[4096];
            int n;
            while ((n = in.read(b)) > 0) out.write(b, 0, n);
            return out.toString("UTF-8");
        } catch (Exception e) {
            return "";
        }
    }

    private boolean httpOk() {
        try {
            HttpURLConnection c = (HttpURLConnection) new URL("http://127.0.0.1:" + PORT + "/api/state").openConnection();
            c.setConnectTimeout(1000);
            c.setReadTimeout(1500);
            int code = c.getResponseCode();
            c.disconnect();
            return code == 200;
        } catch (Exception e) {
            return false;
        }
    }
}
