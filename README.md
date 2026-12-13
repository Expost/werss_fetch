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
  └─ GitHub Contents API → 仓库中的 RSS
```

## 当前仓库

```text
apk/                 当前主线：Android 原生界面、服务、构建脚本
  src/               Java
  res/               通知图标等资源
  assets/            内置 Python 运行时 + 模型（构建资产，通常不提交）
  scripts/           build_apk.sh
ocr/                 可选的远程 OCR 服务（RapidOCR + Docker Compose）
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
- GitHub PAT（Contents API，不 clone）发布 RSS；后续只保留 GitHub 一种发布方式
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

- 服务地址：`https://www.example.com/ocr`
- Token：Bearer token
- 设置后每次 `LocalVision.read()` 先把截图 POST 到远程，失败自动回退本地 LiteOCR

服务端代码在 `ocr/`，自带 Docker Compose 配置（RapidOCR 1.4.4）。

#### 在服务器上部署 OCR

服务器需要 Docker 与 Docker Compose。假设仓库在服务器上：

```bash
cd ocr
cp .env.example .env
# 生成 token 并写进 .env
openssl rand -hex 32
$EDITOR .env

docker compose up -d --build
```

默认只监听 `127.0.0.1:3390`，用 Caddy/Nginx 反代到 HTTPS。Caddy 配置示例：

```caddy
www.example.com {
    handle /ocr* {
        request_body { max_size 12MB }
        reverse_proxy 127.0.0.1:3390
    }
}
```

验证：

```bash
curl https://www.example.com/health
curl -X POST \
  -H "Authorization: Bearer $WERSS_OCR_TOKEN" \
  -H "Content-Type: image/png" \
  --data-binary @screen.png \
  https://www.example.com/ocr
```

然后在 App「设置 → 远程 OCR」填：

- 服务地址：`https://www.example.com/ocr`
- Token：与 `.env` 里的 `WERSS_OCR_TOKEN` 相同

服务端要求 `WERSS_OCR_TOKEN` 非空；请求失败会自动回退手机本地 OCR。更完整的说明见
[`ocr/README.md`](ocr/README.md)。

### 设置 → Bark 通知

当某个公众号一轮里完全拿不到文章页（连续 3 篇失败）时，可额外发 Bark 推送：

- Bark 服务器：留空使用 `https://api.day.app`
- Bark token/key：在 Bark App 里获取的设备 key
- 勾选「抓取通道完全失效时发送 Bark 通知」
- 默认同一个异常 3 小时内只推一次，避免刷屏

### 发布：GitHub（只支持 GitHub）

发布走 GitHub Contents API，不 clone 仓库。首次配置前需要创建仓库并申请 token。

#### 1. 创建仓库

在 GitHub 新建一个仓库，例如 `wxrss`：

- 建议 **Public**：RSS 阅读器要直接通过 raw URL 读取文件
- 分支用 `main`
- 仓库可以为空，不需要预先创建目录或 workflow

发布后的文件默认放在仓库根目录，例如：

```text
wxrss/
  guoke.xml
  果壳.xml
  机器之心.xml
```

实际文件名由 `git_path` 模板决定，默认 `{name}.xml`。

#### 2. 申请 Fine-grained personal access token

1. GitHub 右上角头像 → `Settings`
2. 左侧最下方 → `Developer settings`
3. `Personal access tokens` → `Fine-grained tokens`
4. `Generate new token`
5. 按下面填写：

| 字段 | 值 |
|---|---|
| Token name | 例如 `werss-feed` |
| Expiration | 按需选择，建议 90 天 |
| Repository access | `Only select repositories`，只选刚创建的仓库 |
| Permissions → Repository permissions → Contents | `Read and write` |
| Permissions → Metadata | 自动为 `Read-only` |

生成后复制 `github_pat_...` 开头的 token。token 只显示一次，丢了只能重新生成。

#### 3. 在 APK 中设置

打开 App → 右上角 `⋯` → `设置` → `发布到 GitHub`：

1. 仓库填 `owner/repo`，例如 `yourname/wxrss`
2. 分支填 `main`
3. 路径保留 `{name}.xml`
4. PAT 填刚生成的 `github_pat_...`
5. 勾选 `启用发布`
6. 点 `保存发布设置`

保存后做一次「抓取」或「测试」，日志出现类似下面即表示发布成功：

```text
GitHub 发布成功：果壳 -> yourname/wxrss/果壳.xml (25e47d719e2e)
```

也可以直接改 `config.json`：

```json
{
  "publish_enabled": true,
  "git_repo": "yourname/wxrss",
  "git_branch": "main",
  "git_path": "{name}.xml",
  "git_token": "github_pat_xxx"
}
```

说明：

- `git_repo` 支持 `owner/repo`、`https://github.com/owner/repo`、`git@github.com:owner/repo.git`
- `git_path` 支持 `{name}`（公众号名称）和 `{slug}`（英文短名）
- 不会 clone；每次只对当前 feed 调用 Contents API，内容没变时不会产生 commit
- 仓库 Public 时，阅读器可以直接订阅：
  `https://raw.githubusercontent.com/yourname/wxrss/main/<文件名>.xml`

### 设置 → 抓取

- `保存文章全文到 RSS`：关闭后只保存标题/时间/链接，RSS 不输出正文

## APK 构建

前置：Git LFS、JDK 17、Android SDK platform 29、build-tools 34。

`apk/assets/bootstrap.tar.gz` 是内置 Python 运行时和手机端代码的打包资产，由 Git LFS 管理。
首次 clone 前安装 Git LFS；已经 clone 的仓库需要单独拉取：

```bash
git lfs install
git lfs pull
```

然后构建：

```bash
apk/scripts/build_apk.sh
# 产物：apk/build/werss.apk
```

没有安装 Git LFS 或没有执行 `git lfs pull` 时，仓库里只有指针文件，构建脚本会直接报错。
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
