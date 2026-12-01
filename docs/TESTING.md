# 抓取逻辑测试规则

> **硬规则：任何与抓取逻辑相关的 bug 修复，必须同时补一个回归测试。**
> 只改代码不补测试，视为未完成。测试必须能在没有手机、没有微信的情况下跑。

## 必须跑

```bash
backup/tests/test_all.sh
```

它使用项目 venv 运行 `backup/tests/test_*.py` 全部历史用例。

## 抓取错误 → 必须覆盖的场景

| 场景 | 最低测试 |
|---|---|
| 卡片解析 | 标题折行、右侧图片标签（AI+/INEWCAR）、头像/短标题、紧凑行 |
| 「余下 N 篇」/「查看更多」 | 展开后隐藏文章能抓到；不会把下一组的「余下」算到当前组 |
| 组完整性 | 少了 idx 时 `completed=0`，prefix/floor 不动 |
| prefix 推进 | 组完整才推进；到底、正常边界都要有 |
| 重复卡片 | 同一篇不会反复点；屏蔽只在当前屏生效 |
| 页面失败 | 连续 3 次拿不到页面要熔断；状态不推进 |
| 取数失败 | 无效文章不保存、不推进状态 |
| 调度 | 提前/手动跑完不能吃掉当天计划；未完成才补跑 |
| 全文开关 | 关闭时新文章不落正文、RSS 不输出 content:encoded |
| 发布 | HTTP 发布 URL/token/请求体正确；不依赖 git |
| 视觉/OCR 缓存 | 同屏复用、换屏重 OCR；raw 截图失败回退 PNG |

## 写法

- 优先用 `backup/tests/test_group_more.py` 的 FakeDev/FakeVision/FakeStore 模拟列表和组。
- 用真实 `werss.profiles.parse`，不要 mock 掉解析器。
- 测试要确定性：不依赖当前时间、真实手机、网络；时间用 fake datetime，HTTP 用本地 Server。
- 每个用例只断言“用户可见结果”：保存了哪些 `(mid, idx)`、prefix/floor、RSS 内容、错误码。

## 修改流程

1. 复现问题，先写失败测试。
2. 修代码。
3. `backup/tests/test_all.sh` 全过。
4. 真机回归一次；若真机行为与测试模型不同，补测试模型，而不是只修代码。

## 健康检查与 supervisor

`GET /api/health` 返回 `ok/pid/started/now`；APK 前台服务每 10 秒检查，连续 3 次失败后重启 Python，进程退出时也会自动重启并通知。

## 多时段排期

`_schedule_times` 支持 `schedules: ["09:30","15:20"]` 和旧的逗号字符串；`backup/tests/test_scheduler.py` 覆盖下一个时段选择。

## 文章抓取时间

`/api/articles` 返回 `fetched_at`，由数据库 `created_at`（UTC）转成东八区展示；对应测试 `backup/tests/test_articles_time.py`。

## OCR 噪声记录

每次点开文章后会对比 OCR 卡片标题和 CDP 页面标题，写入：

```text
$WERSS_HOME/ocr_noise.jsonl
```

一行一个 JSON，包含 `kind`（`short_fragment` / `different` / `cdp_fragment`）、OCR 标题、CDP 标题、账号、mid/idx、卡片坐标。用于后续决定候选降级/过滤规则；当前**只记录，不改变抓取行为**。
