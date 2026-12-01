# 历史版本备份

这里的代码是 **历史参考**，当前 APK 运行不依赖这些目录。  
当前主线是：

- `apk/`：Android 原生界面 + APK 构建
- `site/`：Cloudflare Worker + KV
- `docs/`：开发和运行文档

## 目录

- `server/`：旧服务器版（ADB 驱动手机）的 `werss/`、配置和 systemd 脚本
- `phone/`：旧 Termux 手机版的 `mobile/`、部署和 Bootstrap 脚本
- `tests/`：旧 Python 运行时的回归测试

## 说明

- APK 内部的 Python 运行时/包已打包在 `apk/assets/bootstrap.tar.gz`，不需要这些目录才能安装 APK
- 如果要重新构建 APK 内的 Python 层，可参考这些历史代码和 `apk/README.md`
- 旧测试可用：
  ```bash
  backup/tests/test_all.sh
  ```
- 旧代码路径仅作参考，当前 APK 的 Java 代码在 `apk/src/`
