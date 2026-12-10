package com.expost.werss;

import android.app.Activity;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.view.View;
import android.view.ViewGroup;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

public class SettingsActivity extends Activity {
    private LinearLayout root;
    private CheckBox fullText;
    private CheckBox pubEnabled;
    private EditText pubRepo;
    private EditText pubGitToken;
    private EditText pubBranch;
    private EditText pubPath;
    private TextView fullStatus;
    private CheckBox remoteOcr;
    private EditText remoteOcrUrl;
    private EditText remoteOcrToken;
    private TextView remoteOcrStatus;
    private CheckBox bark;
    private EditText barkServer;
    private EditText barkToken;
    private TextView barkStatus;
    private TextView pubStatus;
    private EditText jitterInput;
    private EditText retryInput;
    private EditText gapMinInput;
    private EditText gapMaxInput;
    private TextView schedStatus;
    private boolean loaded = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Ui.BAR);
        getWindow().setNavigationBarColor(Color.WHITE);
        int flags = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
        if (Build.VERSION.SDK_INT >= 26) flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        getWindow().getDecorView().setSystemUiVisibility(flags);
        build();
        load();
    }

    private void build() {
        root = Ui.vertical(this);
        root.setBackgroundColor(Ui.BG);
        root.addView(Ui.topBar(this, "设置", "‹", v -> finish(), null));
        addBorder();

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout body = Ui.vertical(this);
        body.setPadding(Ui.dp(this, 16), Ui.dp(this, 12), Ui.dp(this, 16), Ui.dp(this, 28));
        scroll.addView(body);

        body.addView(section("抓取"));
        LinearLayout group1 = group();
        fullText = Ui.check(this, "保存文章全文到 RSS");
        group1.addView(fullText);
        TextView hint = Ui.text(this, "关闭后新文章只保存标题/时间/链接，RSS 不再输出正文。",
                12, Ui.MUTED, false);
        hint.setPadding(0, 0, 0, Ui.dp(this, 8));
        group1.addView(hint);
        fullStatus = Ui.text(this, "只存标题/时间/链接", 12, Ui.MUTED, false);
        group1.addView(fullStatus);
        group1.addView(Ui.button(this, "保存抓取设置", Ui.PRIMARY, Color.WHITE,
                        v -> saveFull()),
                new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT));
        body.addView(group1, bodyLp());

        body.addView(section("远程 OCR"));
        LinearLayout groupOcr = group();
        remoteOcr = Ui.check(this, "使用远程 OCR 服务");
        groupOcr.addView(remoteOcr);
        groupOcr.addView(label("OCR 服务地址"));
        remoteOcrUrl = Ui.input(this, "https://www.imatbk.com/ocr", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        remoteOcrUrl.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        groupOcr.addView(remoteOcrUrl, fieldLp());
        groupOcr.addView(label("OCR token（留空则不修改）"));
        remoteOcrToken = Ui.input(this, "Bearer token", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        remoteOcrToken.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        groupOcr.addView(remoteOcrToken, fieldLp());
        remoteOcrStatus = Ui.text(this, "", 12, Ui.MUTED, false);
        remoteOcrStatus.setPadding(0, 0, 0, Ui.dp(this, 8));
        groupOcr.addView(remoteOcrStatus);
        groupOcr.addView(Ui.button(this, "保存远程 OCR 设置", Ui.PRIMARY, Color.WHITE,
                        v -> saveRemoteOcr()),
                new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT));
        body.addView(groupOcr, bodyLp());

        body.addView(section("Bark 通知"));
        LinearLayout groupBark = group();
        bark = Ui.check(this, "抓取通道完全失效时发送 Bark 通知");
        groupBark.addView(bark);
        groupBark.addView(label("Bark 服务器（留空用 https://api.day.app）"));
        barkServer = Ui.input(this, "https://api.day.app", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        barkServer.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        groupBark.addView(barkServer, fieldLp());
        groupBark.addView(label("Bark token/key（留空则不修改）"));
        barkToken = Ui.input(this, "Bark device key", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        barkToken.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        groupBark.addView(barkToken, fieldLp());
        barkStatus = Ui.text(this, "", 12, Ui.MUTED, false);
        barkStatus.setPadding(0, 0, 0, Ui.dp(this, 8));
        groupBark.addView(barkStatus);
        groupBark.addView(Ui.button(this, "保存 Bark 设置", Ui.PRIMARY, Color.WHITE,
                        v -> saveBark()),
                new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT));
        body.addView(groupBark, bodyLp());

        body.addView(section("调度"));
        LinearLayout groupSched = group();
        groupSched.addView(label("时间抖动范围（±分钟）"));
        jitterInput = Ui.input(this, "例如 90", "90",
                InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL);
        jitterInput.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        groupSched.addView(jitterInput, fieldLp());
        groupSched.addView(label("失败后重试（分钟）"));
        retryInput = Ui.input(this, "例如 30", "30",
                InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL);
        retryInput.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        groupSched.addView(retryInput, fieldLp());
        groupSched.addView(label("账号间隔最小（秒）"));
        gapMinInput = Ui.input(this, "例如 25", "25", InputType.TYPE_CLASS_NUMBER);
        gapMinInput.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        groupSched.addView(gapMinInput, fieldLp());
        groupSched.addView(label("账号间隔最大（秒）"));
        gapMaxInput = Ui.input(this, "例如 90", "90", InputType.TYPE_CLASS_NUMBER);
        gapMaxInput.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        groupSched.addView(gapMaxInput, fieldLp());
        TextView schedHint = Ui.text(this,
                "时间抖动：计划点前后随机偏移，90 表示最多约 ±1.5 小时。\n"
                        + "账号间隔：一个号结束后，下一个号开始前随机等 25~90 秒。",
                12, Ui.MUTED, false);
        schedHint.setPadding(0, 0, 0, Ui.dp(this, 8));
        groupSched.addView(schedHint);
        schedStatus = Ui.text(this, "", 12, Ui.MUTED, false);
        schedStatus.setPadding(0, 0, 0, Ui.dp(this, 8));
        groupSched.addView(schedStatus);
        groupSched.addView(Ui.button(this, "保存调度设置", Ui.PRIMARY, Color.WHITE,
                        v -> saveSchedule()),
                new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT));
        body.addView(groupSched, bodyLp());

        body.addView(section("发布到 GitHub"));
        LinearLayout group2 = group();
        group2.addView(label("Git 仓库（owner/repo）"));
        pubRepo = Ui.input(this, "例如 Expost/wxrss", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        pubRepo.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        group2.addView(pubRepo, fieldLp());
        group2.addView(label("Git PAT（留空则不修改）"));
        pubGitToken = Ui.input(this, "github_pat_...", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        pubGitToken.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        group2.addView(pubGitToken, fieldLp());
        group2.addView(label("分支"));
        pubBranch = Ui.input(this, "main", "main", InputType.TYPE_CLASS_TEXT);
        pubBranch.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        group2.addView(pubBranch, fieldLp());
        group2.addView(label("文件路径模板"));
        pubPath = Ui.input(this, "{name}.xml", "{name}.xml", InputType.TYPE_CLASS_TEXT);
        pubPath.setBackground(Ui.bordered(this, Ui.SURFACE, Ui.LINE, 8));
        group2.addView(pubPath, fieldLp());
        pubEnabled = Ui.check(this, "启用发布");
        group2.addView(pubEnabled);
        pubStatus = Ui.text(this, "", 12, Ui.MUTED, false);
        pubStatus.setPadding(0, 0, 0, Ui.dp(this, 8));
        group2.addView(pubStatus);
        group2.addView(Ui.button(this, "保存发布设置", Ui.PRIMARY, Color.WHITE,
                        v -> savePublish()),
                new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT));
        body.addView(group2, bodyLp());

        root.addView(scroll, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        setContentView(root);
    }

    private LinearLayout group() {
        LinearLayout g = Ui.vertical(this);
        g.setBackgroundColor(Color.WHITE);
        g.setPadding(Ui.dp(this, 14), Ui.dp(this, 10), Ui.dp(this, 14), Ui.dp(this, 14));
        return g;
    }

    private LinearLayout.LayoutParams bodyLp() {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = Ui.dp(this, 20);
        return lp;
    }

    private LinearLayout.LayoutParams fieldLp() {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = Ui.dp(this, 10);
        return lp;
    }

    private TextView section(String s) {
        TextView t = Ui.text(this, s, 12, Ui.MUTED, false);
        t.setPadding(Ui.dp(this, 2), Ui.dp(this, 14), 0, Ui.dp(this, 7));
        return t;
    }

    private TextView label(String s) {
        TextView t = Ui.text(this, s, 13, Ui.MUTED, false);
        t.setPadding(0, Ui.dp(this, 8), 0, Ui.dp(this, 5));
        return t;
    }

    private void addBorder() {
        View v = new View(this);
        v.setBackgroundColor(Ui.LINE);
        root.addView(v, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(this, 1)));
    }

    private void load() {
        new Thread(() -> {
            JSONObject settings = null;
            JSONObject pub = null;
            try {
                settings = Api.get("/api/settings");
                pub = Api.get("/api/publish");
            } catch (Exception ignored) {
            }
            final JSONObject fs = settings;
            final JSONObject fp = pub;
            runOnUiThread(() -> {
                if (fs != null) {
                    fullText.setChecked(fs.optBoolean("fetch_full_text", true));
                    fullStatus.setText(fullText.isChecked() ? "保存全文" : "只存标题/时间/链接");
                    jitterInput.setText(fmtNum(fs.optDouble("jitter_min", 90)));
                    retryInput.setText(fmtNum(fs.optDouble("retry_minutes", 30)));
                    gapMinInput.setText(fmtNum(fs.optDouble("gap_min", 25)));
                    gapMaxInput.setText(fmtNum(fs.optDouble("gap_max", 90)));
                    remoteOcr.setChecked(fs.optBoolean("remote_ocr_enabled", false));
                    remoteOcrUrl.setText(fs.optString("remote_ocr_url", ""));
                    remoteOcrStatus.setText(fs.optBoolean("has_remote_ocr_token", false)
                            ? "已保存 OCR token" : "未保存 OCR token");
                    bark.setChecked(fs.optBoolean("bark_enabled", false));
                    barkServer.setText(fs.optString("bark_server", ""));
                    barkStatus.setText(fs.optBoolean("has_bark_token", false)
                            ? "已保存 Bark token" : "未保存 Bark token");
                    schedStatus.setText("当前抖动 ±" + fmtNum(fs.optDouble("jitter_min", 90))
                            + " 分钟 · 间隔 " + fmtNum(fs.optDouble("gap_min", 25))
                            + "~" + fmtNum(fs.optDouble("gap_max", 90)) + " 秒");
                }
                if (fp != null) {
                    pubRepo.setText(fp.optString("repo", ""));
                    pubBranch.setText(fp.optString("branch", "main"));
                    pubPath.setText(fp.optString("path", "{name}.xml"));
                    pubEnabled.setChecked(fp.optBoolean("enabled", false));
                    pubStatus.setText("GitHub · " + (fp.optBoolean("has_git_token", false)
                            ? "已保存 token" : "未保存 token"));
                }
                loaded = true;
            });
        }).start();
    }

    private String fmtNum(double v) {
        return v == Math.rint(v) ? String.valueOf((long) v) : String.valueOf(v);
    }

    private void saveSchedule() {
        new Thread(() -> {
            try {
                JSONObject body = new JSONObject();
                body.put("jitter_min", Double.parseDouble(jitterInput.getText().toString().trim()));
                body.put("retry_minutes", Double.parseDouble(retryInput.getText().toString().trim()));
                body.put("gap_min", Integer.parseInt(gapMinInput.getText().toString().trim()));
                body.put("gap_max", Integer.parseInt(gapMaxInput.getText().toString().trim()));
                JSONObject r = Api.post("/api/settings", body);
                runOnUiThread(() -> {
                    if (r.has("error")) {
                        Toast.makeText(this, r.optString("error"), Toast.LENGTH_SHORT).show();
                        return;
                    }
                    Toast.makeText(this, "调度设置已保存", Toast.LENGTH_SHORT).show();
                    load();
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "保存失败：" + e.getMessage(),
                        Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void saveFull() {
        boolean full = fullText.isChecked();
        new Thread(() -> {
            try {
                JSONObject r = Api.post("/api/settings",
                        new JSONObject().put("fetch_full_text", full));
                runOnUiThread(() -> {
                    fullStatus.setText(full ? "保存全文" : "只存标题/时间/链接");
                    if (r.has("error")) {
                        Toast.makeText(this, r.optString("error"), Toast.LENGTH_SHORT).show();
                    } else {
                        Toast.makeText(this, "抓取设置已保存", Toast.LENGTH_SHORT).show();
                    }
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "保存失败：" + e.getMessage(),
                        Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void saveRemoteOcr() {
        String url = remoteOcrUrl.getText().toString().trim();
        String token = remoteOcrToken.getText().toString().trim();
        boolean enabled = remoteOcr.isChecked();
        if (enabled && url.isEmpty()) {
            Toast.makeText(this, "远程 OCR 地址不能为空", Toast.LENGTH_SHORT).show();
            return;
        }
        new Thread(() -> {
            try {
                JSONObject body = new JSONObject()
                        .put("remote_ocr_enabled", enabled)
                        .put("remote_ocr_url", url);
                if (!token.isEmpty()) body.put("remote_ocr_token", token);
                JSONObject r = Api.post("/api/settings", body);
                runOnUiThread(() -> {
                    if (r.has("error")) {
                        Toast.makeText(this, r.optString("error"), Toast.LENGTH_SHORT).show();
                        return;
                    }
                    remoteOcrToken.setText("");
                    Toast.makeText(this, "远程 OCR 设置已保存", Toast.LENGTH_SHORT).show();
                    load();
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "保存失败：" + e.getMessage(),
                        Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void saveBark() {
        String server = barkServer.getText().toString().trim();
        String token = barkToken.getText().toString().trim();
        boolean enabled = bark.isChecked();
        new Thread(() -> {
            try {
                JSONObject body = new JSONObject()
                        .put("bark_enabled", enabled)
                        .put("bark_server", server);
                if (!token.isEmpty()) body.put("bark_token", token);
                JSONObject r = Api.post("/api/settings", body);
                runOnUiThread(() -> {
                    if (r.has("error")) {
                        Toast.makeText(this, r.optString("error"), Toast.LENGTH_SHORT).show();
                        return;
                    }
                    barkToken.setText("");
                    Toast.makeText(this, "Bark 设置已保存", Toast.LENGTH_SHORT).show();
                    load();
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "保存失败：" + e.getMessage(),
                        Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void savePublish() {
        String repo = pubRepo.getText().toString().trim();
        String gitToken = pubGitToken.getText().toString().trim();
        String branch = pubBranch.getText().toString().trim();
        String path = pubPath.getText().toString().trim();
        boolean enabled = pubEnabled.isChecked();
        new Thread(() -> {
            try {
                if (repo.isEmpty()) {
                    runOnUiThread(() -> Toast.makeText(this, "Git 仓库不能为空",
                            Toast.LENGTH_SHORT).show());
                    return;
                }
                JSONObject body = new JSONObject();
                body.put("mode", "git").put("repo", repo)
                        .put("branch", branch.isEmpty() ? "main" : branch)
                        .put("path", path.isEmpty() ? "{name}.xml" : path)
                        .put("enabled", enabled);
                if (!gitToken.isEmpty()) body.put("git_token", gitToken);
                JSONObject r = Api.post("/api/publish", body);
                runOnUiThread(() -> {
                    if (r.has("error")) {
                        Toast.makeText(this, r.optString("error"), Toast.LENGTH_SHORT).show();
                        return;
                    }
                    pubGitToken.setText("");
                    Toast.makeText(this, "发布设置已保存", Toast.LENGTH_SHORT).show();
                    load();
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "保存失败：" + e.getMessage(),
                        Toast.LENGTH_SHORT).show());
            }
        }).start();
    }
}
