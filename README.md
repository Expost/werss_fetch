# werss_fetch

把微信公众号文章抓取成 RSS 的 **root-only Android APK**。

APK 内置 Python 抓取引擎、OCR 模型和原生 Android 界面；手机上的操作全部由 APK 完成，不再需要 Termux 或服务器。

```text
APK(原生 UI + root Python)
  ├─ 打开微信、公众号历史消息
  ├─ OCR 识别列表卡片
  ├─ 用 CDP 读取文章标题/链接/正文
  ├─ SQLite 入库
  ├─ 生成 feed/<slug>/rss.xml
  └─ POST 到 Cloudflare Worker → 公开 RSS 站点
```

## 当前仓库

```text
apk/                 当前主线：Android 原生界面、服务、构建脚本
  src/               Java
  res/               通知图标等资源
  assets/            内置 Python 运行时 + 模型（构建资产，通常不提交）
  scripts/           build_apk.sh
site/                Cloudflare Worker + KV
docs/                架构、实现、测试、开发历史
backup/              旧服务器版和 Termux 手机版，仅参考
README.md
```

旧 Termux/服务器代码已归档：

- `backup/server/`：ADB 服务器版、旧配置、systemd
- `backup/phone/`：Termux 版 `mobile/` 和启动脚本
- `backup/tests/`：旧 Python 回归测试

## 功能

- 微信风格原生 Android 界面，不加载 WebView
- 多公众号、单行列表、右侧操作
- 每个公众号可设置**多个每日抓取时间**
- 计划时间带随机抖动，默认 ±90 分钟，不按天跳过
- 记录每篇文章的发布时间、抓取时间和 URL
- 文章全文可选写入 RSS
- GitHub PAT（Contents API，不 clone）或 HTTP 源站发布 RSS
- 前台服务 + Java supervisor：
  - Python 退出或健康检查连续失败时自动重启
  - 崩溃/调试异常发高优先级通知
- 前台服务保留一条低优先级状态通知（Android 要求）

## 安装 APK

### 前置条件

- Android 手机，已 root（Magisk / KernelSU）
- 已安装微信，并完成登录
- 当前校准版本：微信 8.0.63、1080×2160；换版本/分辨率需要重新校准
- 手机已开启开发者调试或可 `adb install`
- Android 13+ 需要允许 APK 通知

### 安装

```bash
adb install -r dist/werss-0.8.0.apk
# 或使用自己构建的 apk/build/werss.apk
adb shell am start -n com.expost.werss/.MainActivity
```

首次启动：

1. 在 Magisk/KernelSU 中给 `werss` root 权限
2. 等待解压内置运行时（约 265MB，首次约 1 分钟）
3. 允许通知权限
4. 保持微信已登录，扫过微信首页/公众号列表即可

### 更新

```bash
adb install -r apk/build/werss.apk
```

签名默认使用 `$HOME/.android/debug.keystore`；不要删除或更换，否则会签名冲突。

## APK 使用

### 公众号

主页面每个公众号一行：

- 左侧：头像、名称、抓取时间、下次时间、已存篇数
- 右侧：`抓取`、`测试`、`记录`、`删除`

- **抓取**：完整抓取并入库、发 RSS、发布
- **测试**：只取最新几篇，不写库
- **记录**：查看文章列表、发布时间、抓取时间、URL
- **删除**：删除配置，保留已抓文章
- 点击账号行：编辑名称和多个抓取时间

### 顶部菜单

点击右上角 `⋯`：

- 添加公众号
- 设置
- 查看日志
- 重启抓取服务
- 关于

### 设置 → 调度

| 设置 | 含义 | 默认 |
|---|---|---:|
| 时间抖动范围 | 计划时间前后随机偏移，单位分钟；90 表示最多约 ±1.5 小时 | 90 |
| 失败后重试 | 失败后多少分钟重试 | 30 |
| 账号间隔最小 | 前一个任务结束后，下一个任务开始前最少等待秒数 | 25 |
| 账号间隔最大 | 上述等待最大秒数 | 90 |

调度规则：

- 不按天跳过
- 每个公众号、每天、每个时段独立抖动
- 同一个时间多个号到期时串行执行，不会并发操作微信
- 一个号结束后，下一个号开始前会按账号间隔随机等待

### 设置 → 远程 OCR

可以关闭手机本地 OCR，改用服务器上的 RapidOCR：

- 服务地址：`https://www.imatbk.com/ocr`
- Token：Bearer token
- 设置后每次 `LocalVision.read()` 先把截图 POST 到远程，失败自动回退本地 LiteOCR

服务端是 `site/ocr_service.py`，自带 Docker Compose 配置（RapidOCR 1.4.4），
可部署到任意服务器并由 Caddy `/ocr` 反向代理。

### 发布：GitHub PAT（不 clone）或 HTTP

`publish.py` 支持两种后端，优先看 `config.json` 里的 `git_repo`：

**GitHub Contents API（推荐，不 clone 仓库）**

```json
{
  "publish_enabled": true,
  "git_repo": "Expost/wxrss",
  "git_branch": "main",
  "git_path": "{name}.xml",
  "git_token": "github_pat_xxx"
}
```

- `git_repo` 支持 `owner/repo`、`https://github.com/owner/repo`、`git@github.com:owner/repo.git`
- `git_token` 用 Fine-grained PAT，权限 `Contents: Read and write`
- `git_path` 默认 `{name}.xml`，支持 `{name}` 和 `{slug}`
- 不会 clone；每次只对当前 feed 调用 Contents API，未变化不产生 commit

**HTTP 源站（Cloudflare / 自有服务器）**

```json
{
  "publish_enabled": true,
  "publish_url": "https://stock.213312.xyz/api/feeds",
  "publish_token": "..."
}
```

设置页现在同时支持 HTTP 和 GitHub 仓库字段；也可以直接改 `config.json` 或调用本机 API：

```bash
curl -X POST http://127.0.0.1:18765/api/publish \
  -H 'Content-Type: application/json' \
  -d '{"mode":"git","repo":"Expost/wxrss","branch":"main","path":"{name}.xml","git_token":"github_pat_xxx","enabled":true}' 
```

### 设置 → 抓取

- `保存文章全文到 RSS`：关闭后只保存标题/时间/链接，RSS 不输出正文

## Cloudflare 站点配置

项目使用 **Workers + KV**，不需要 Pages、R2 或 Access。

```text
APK → POST /api/feeds/<slug> (Bearer token) → Worker → KV
读者 → GET /feed/<slug>.xml → Worker → KV
```

### 方式 A：Wrangler CLI

安装并登录：

```bash
npm install -g wrangler
wrangler login
```

创建 KV：

```bash
cd site
cp wrangler.toml.example wrangler.toml
wrangler kv namespace create FEEDS
```

把输出的 namespace id 填进 `site/wrangler.toml`：

```toml
name = "werss-feeds"
main = "worker.js"
compatibility_date = "2026-01-01"

[[kv_namespaces]]
binding = "FEEDS"
id = "<KV_NAMESPACE_ID>"
```

部署：

```bash
wrangler deploy
```

生成上传 token 并设置为 Worker Secret：

```bash
openssl rand -hex 32
wrangler secret put UPLOAD_TOKEN
```

把 token 和 Worker 地址填进 APK 的「设置 → 发布到网站」。

验证：

```bash
curl https://<worker>.workers.dev/
curl https://<worker>.workers.dev/feeds.json
```

手动上传测试：

```bash
curl -X POST \
  -H "Authorization: Bearer <UPLOAD_TOKEN>" \
  --data-binary @feed/guoke/rss.xml \
  "https://<worker>.workers.dev/api/feeds/guoke?name=果壳"
```

### 方式 B：Cloudflare 网页控制台

1. `Workers & Pages → Create application → Worker`
2. 把 `site/worker.js` 内容粘贴到在线编辑器并 Deploy
3. `Workers & Pages → KV → Create namespace`
4. Worker `Settings → Bindings → KV namespace`，变量名填 `FEEDS`
5. Worker `Settings → Variables and Secrets` 添加 Secret `UPLOAD_TOKEN`
6. 重新 Deploy，得到 `https://<worker>.workers.dev`

完整说明和常见 401/404/413 错误见 [`site/README.md`](site/README.md)。

## APK 构建

前置：JDK 17、Android SDK platform 29、build-tools 34。

```bash
apk/scripts/build_apk.sh
# 产物：apk/build/werss.apk
```

`apk/assets/bootstrap.tar.gz` 是内置 Python 运行时和旧手机代码的打包资产，通常不提交到 Git。  
需要重建 bootstrap 时，参考 `backup/phone/mobile/`、`backup/server/werss/` 和 `apk/README.md`。

## 数据位置

APK 私有目录：

```text
/data/data/com.expost.werss/files/app/
  werss.db         SQLite 文章库
  config.json      账号/发布/调度配置
  feed/            本地 RSS
  runs.jsonl       抓取记录
  ocr_noise.jsonl  OCR 噪声记录
  web.log          Python 服务日志
```

端口固定 `18765`；健康检查：

```bash
curl http://127.0.0.1:18765/api/health
```

## 文档

- [docs/README.md](docs/README.md)：文档索引
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)：架构与实现原理
- [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md)：分层实现教程
- [docs/TESTING.md](docs/TESTING.md)：测试规则与回归测试
- [docs/REVIEW.md](docs/REVIEW.md)：历史审查和风险
- [docs/DEVELOPMENT_HISTORY.md](docs/DEVELOPMENT_HISTORY.md)：原 README 的开发过程记录
- [apk/README.md](apk/README.md)：APK 构建细节

## 已知限制

- 必须 root；截图、input、XWeb 调试 socket 都依赖 root
- 文章列表、导航依赖微信版本和固定屏幕坐标
- 前台服务必须常驻一条通知，这是 Android 的系统约束
- 手机重启后需要打开一次 App，当前没有 boot receiver
- APK 升级不会自动覆盖已解压的 `app/` Python 代码
- 旧服务器版和 Termux 版已归档，不再作为日常运行入口
