# 文档索引

当前仓库以 root APK 为主，Termux/服务器版代码已移动到 `backup/` 作为历史参考。

| 文档 | 内容 |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | 整体架构、微信抓取原理、状态机、APK 外壳、通知/健康检查 |
| [IMPLEMENTATION.md](IMPLEMENTATION.md) | 从零实现的分层讲解：ADB/CDP/OCR/水位线/RSS |
| [TESTING.md](TESTING.md) | 测试规则、历史回归测试、健康检查与 supervisor |
| [REVIEW.md](REVIEW.md) | 历史审查记录和风险清单 |
| [DEVELOPMENT_HISTORY.md](DEVELOPMENT_HISTORY.md) | 按轮次记录的开发过程（原 README 全文） |
| [HUMANIZE_REVIEW.md](HUMANIZE_REVIEW.md) | 拟人逻辑 review 与待决定事项（暂不改代码） |

历史代码：

- `backup/server/`：旧服务器版
- `backup/phone/`：旧 Termux 手机版
- `backup/tests/`：旧 Python 回归测试

APK 构建说明单独放在 [../apk/README.md](../apk/README.md)。
Cloudflare Worker 的部署细节见 [../site/README.md](../site/README.md)。
