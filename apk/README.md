# werss root APK（单 APK，不再需要 Termux）

这是一个 **root-only** 的单 APK 包装：

- APK 内置 Python 3.14 运行时（来自 Termux aarch64 包，已验证可脱离 Termux 前缀运行）
- 首次启动把 `runtime/usr`、已打包的 `app/mobile` + `app/werss` 代码、OCR 模型解压到 APK 私有目录
- 以 root 启动 `python -m mobile.web`，原生 Android 界面通过本机 `http://127.0.0.1:18765` 管理抓取
- 原生界面是微信风格浅色列表：账号操作在右、左上角 ⋯ 下拉菜单；不再加载 WebView
- 公众号支持多个每日抓取时间；排期会取下一个时间点
- 前台服务保留一条低优先级状态通知，图标是自定义 W；用于保活和 supervision
- Java supervisor：每 10 秒请求 `/api/health`，连续 3 次失败或进程退出会自动重启并通知
- 「设置 → 调度」可修改抖动范围、失败重试分钟、账号之间最小/最大等待秒数
- 抓取失败/微信调试通道失效/Python 崩溃时，Python 或 Java 通过显式广播交给 `NotificationReceiver` 发高优先级系统通知
- 不需要安装或打开 Termux；需要 Magisk/KernelSU 给 APK root 授权
- 首次启动若检测到 `/data/data/com.termux/files/home/werss_app/werss.db`，会复制旧库（只在 APK 库不存在时）

## 构建

前提：Git LFS、JDK 17、Android SDK platform 29、build-tools 34。

`apk/assets/bootstrap.tar.gz` 由 Git LFS 管理，clone 后先拉取：

```bash
git lfs install
git lfs pull
```

内容布局：

```
runtime/usr/...      # Python 运行时（bin/python3.14, lib/python3.14, 依赖 .so）
app/mobile/...       # 历史 Termux 手机版代码（现归档 backup/phone/mobile）
app/werss/...        # 通用抓取代码（现归档 backup/server/werss）
app/models/...       # det.onnx / rec.onnx
app/config.json      # 默认配置（发布默认关闭）
```

构建 APK：

```bash
apk/scripts/build_apk.sh
# 产物：apk/build/werss.apk
```

签名默认使用 `$HOME/.android/debug.keystore`，可用 `KEYSTORE=...` 覆盖。
不要删除或替换这个 keystore，否则 `adb install -r` 会报签名冲突。

安装/启动：

```bash
adb install -r apk/build/werss.apk
adb shell am start -n com.expost.werss/.MainActivity
```

首次启动会解压约 265MB 运行时，需等待；在 Magisk 里给 `werss` root 权限。
之后打开 App 就是原生 Android 配置/抓取界面（不再加载 WebView），抓取由 APK 内 root Python 完成。

## 已知限制

- **必须 root**：截图、input、XWeb 调试 socket、root 服务都依赖 Magisk/KernelSU。
- **不要和 Termux 版同时运行**：两套服务会同时操作微信。切换前先停 Termux 的 00-werss 服务，只用 APK。
- 端口固定 18765；抓取失败/重启后服务会重新拉起，但旧 Python 进程会在启动前被结束。
- 通知权限：Android 13+ 需要允许「通知」；APK 首次启动会请求，拒绝后可在系统设置里重新打开。
- 前台服务会常驻一条低优先级状态通知，这是 Android 前台服务的系统要求；已改成 W 图标、无声音、无振动、不可展开打扰。
- 内置运行时约 265MB，APK 约 106MB（0.8.0）；首次解压占用约 280MB。已去掉 scipy/pip，OCR 连通域改为纯 numpy。
- APK 升级不会自动重解压 `app/` 代码；升级后需要清数据（会丢 APK 自己的库）或后续加版本化 bootstrap。
- 文章全文/标题/分组的逻辑与 Termux 版完全同一份；发布只走 GitHub Contents API，不 clone，不内置 git/ssh。
- 微信版本/屏幕坐标仍是当前 8.0.63 + 1080×2160 校准；换微信版本仍需调整。
