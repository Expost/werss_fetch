> **仓库整理说明（2026-12）**：当前主线是 `apk/`。文中出现的 `mobile/`、`werss/`、`tests/`、`scripts/` 路径属于历史布局，源码已归档到 `backup/phone/`、`backup/server/`、`backup/tests/`，仅作参考。

> **2026-12-01 说明**：本文是 2026-11-30 的审查记录，其中“水位线/base/连续 2~6 篇/max_n”结论对应旧实现。
> 手机端已按更新(mid)分组的 prefix/floor 状态机重写，当前设计见 ARCHITECTURE.md 14.3 / 14.5.6。

# 代码与实现方案 Review

> 审查日期：2026-10-27
> 审查范围：`mobile/`、`werss/`、`docs/ARCHITECTURE.md`、`docs/IMPLEMENTATION.md`、`README.md`
> 审查方式：逐行静态阅读 + `py_compile` + 用假设备对象做状态机模拟；未在真机上完整回归。
> **状态（2026-10-27）**：P0-1/P0-2、P1-1~P1-9 已完成代码修复并补了 `tests/test_watermark.py`；
> P2 中模型复用、状态缓存、配置/日志原子写已做，日期快速停止/CDP 复用等仍待做。
> 本次只修手机端（mobile/engine.py 及共用模块）；服务器版 `werss/run.py` 仍是旧状态机，未迁移。
> 下文行号对应**修复前**版本，修复后请以当前代码为准。
> **后续（2026-10-29 ~ 11-29）又修了**：取数缺时间（轮询 6 秒 + `valid()` 校验时间）、
> `publish_text` 误取作者名、标题跳过补回、缺时间行自愈、重复点同一卡片、
> 死循环补跑。当前行为以 `mobile/engine.py` 和 `docs/IMPLEMENTATION.md` 为准。

## 0. 结论摘要

| 级别 | 数量 | 关键词 |
|---|---:|---|
| P0 | 2 | 水位线提前推进 / 未完成扫描也落水位线，都会永久漏文 |
| P1 | 9 | 文章身份校验、首抓未知日期、主页回顶、Web 输入与 CSRF、RSS 时间戳、配置原子性、测试缺失 |
| P2 | 16 | 性能缓存、OCR 合并、状态轮询开销、输入边界、可观测性 |
| 文档 | 7 | 水位线伪代码、首抓完成条件、服务器/手机逻辑差异、验收标准 |

最重要的结论：**当前实现不是“偶尔漏一篇”，而是在“一个号一天多次群发”这个常见场景下，每轮只抓最新一次群发，之后所有更早群发的当天文章都会永久丢失，而且日志显示成功。** 这不是偶发，已用假设备复现。

---

## 1. 复现证据

用假 Device/Vision/Store 跑 `engine.run_account`，构造同一天 4 次不同群发（mid 10/9/8/7，初始水位线 `(1,1)`，`max_n=3`），结果：

```text
run1: {'new': 1, 'opened': 3, 'hit_limit': 0}   wm=(10,1) saved=[mid=10]
run2: {'new': 0, 'opened': 3, 'hit_limit': 0}   wm=(10,1) saved=[mid=10]
run3: {'new': 0, 'opened': 3, 'hit_limit': 0}   wm=(10,1) saved=[mid=10]
```

mid=9/8/7 三篇永远没有机会被保存；`hit_limit=0`，也不会触发补跑。

第二个模拟：首抓当天 4 篇，`back_to_profile` 在第 3 篇后失败（模拟误触/浮层），结果：

```text
run1: {'new': 3, 'opened': 3, 'hit_limit': 0}   wm=(10,1) saved=[10,9,8]
run2: {'new': 0, 'opened': 1, 'hit_limit': 0}   wm=(10,1) saved=[10,9,8]
```

第 4 篇（mid=7）在首抓时没抓到，但水位线仍被落到了最新一篇 10，下一轮直接把它当边界外旧文。

---

## 2. P0（会导致静默、永久丢数据）

### P0-1 水位线在整轮扫描完成前推进，跨群发必漏

**位置**

- `mobile/engine.py:280`：`elif data['mid'] < wmid` 用当前水位线判断边界
- `mobile/engine.py:302-306`：每存一篇就 `set_watermark`，并立刻把 `wmid/widx` 改成新值
- `mobile/engine.py:327`：`hit_limit` 只看 `new >= max_n or timed_out`

**触发条件**

一个号一天有多次群发（不同 mid），且第一次抓到的文章之后还有更早群发的当天文章。第一次保存后 `wmid` 变成新 mid，下一张卡片 mid 更小，直接进入边界分支；连续 2 篇更早就停止。由于 `new` 只有 1，没到 `max_n`，`hit_limit=0`，不会补跑。

**后果**

- 当天更早的群发全部丢失，且日志正常写“新增 1 篇”，用户看不出来。
- 水位线已经越过这些文章，之后手工重跑也不会再抓（`mid < wmid` 直接停）。
- 这个问题在“一天发多条”的号上概率很高，不是边角场景。
- 已经在跑的库里可能已经漏过文章；修复代码不会自动补历史。需要补时，把该号的 `max_mid/max_idx` 调回漏抓之前，或加一次性回填模式（指定日期范围），不能只靠“再点一次立即抓取”。

**修复建议**

水位线是“本轮扫描的起点快照”，不是“已保存的最大值”。本轮内不要改它：

```python
base_mid, base_idx = store.watermark(slug)   # 本轮固定的边界
scan_max = None                             # 本轮遇到的最大 key（含重复文章）
completed = False                           # 是否真正走到边界/当天末尾

fresh = mid > base_mid or (mid == base_mid and idx > base_idx)
if mid < base_mid:
    completed = True
    break

if fresh:
    inserted = store.save(data)
    scan_max = max(scan_max, (mid, idx))
    # 注意：这里不写库里的水位线

if completed and scan_max is not None:
    store.set_watermark(slug, *max((base_mid, base_idx), scan_max))
```

补充规则：

1. 因预算耗尽、单次超时、`back_to_profile` 失败、连续空屏而退出时，`completed=False`，**不落水位线**，并让 `hit_limit=1` 安排补跑。
2. 本轮遇到重复文章（`store.save` 返回 False）也要更新 `scan_max`，否则补跑会把它们重新当成“新文章”计数。
3. `hit_limit` 的语义应改成“本轮未完成扫描”，而不是只判断 `new >= max_n`。
4. 同一 mid 的兄弟篇仍按 idx 继续扫描；边界只在 `mid < base_mid` 时成立。

**验收用例**

- 一天 3 次群发、每次 1 篇、`max_n=3`：一轮应保存 3 篇；第二轮 0 篇。
- 一天 3 次群发、`max_n=1`：第一轮保存 1 篇并 `hit_limit=1`；补跑后保存剩余 2 篇；不能跳号。
- 中途 `back_to_profile` 失败：水位线不动，下一轮从原位置继续。

### P0-2 未完成扫描也会落首抓水位线

**位置**：`mobile/engine.py:327-334`

```python
hit_limit = int((new >= max_n or timed_out) and not reached_old)
if first_run and not hit_limit:
    if newest_key:
        store.set_watermark(slug, *newest_key)
```

**触发条件**

首抓当天，刚保存 1~N 篇后，`back_to_profile` 返回 False、连续空屏耗尽预算、或者其它异常路径导致循环 `break`；此时 `new < max_n`、`timed_out=False`，`hit_limit=0`，于是把水位线落到 `newest_key`。

**后果**：当天还没抓到的文章 mid 更小，下一轮走常规边界分支，连续 2 篇更早就停；这些文章永久丢失。上面第 1 节第二个模拟就是这一条。

**修复建议**：引入 `completed` 标志，只有 `completed=True` 时才允许落首抓水位线；所有异常退出都保持 `(0,0)`（或保持本轮开始时的值），并返回 `hit_limit=1` 以便补跑。同时把 `first_run and not hit_limit` 改成 `first_run and completed`。

**验收用例**：首抓 4 篇，第 2 篇后模拟返回失败；下一轮仍应能抓到第 3、4 篇。

---

## 3. P1（会造成错误数据、可靠性下降或安全问题）

### P1-1 文章身份校验不足，可能把别的号/上一篇存到当前号

**位置**

- `mobile/engine.py:118-120`：`valid` 只检查 `mid` 和 `title`
- `mobile/engine.py:49-66`：`extract` 直接信任 CDP 返回的 `biz/mid/idx/url`
- `mobile/engine.py:25-46`：等待文章页超时后会退回“任意 mp.weixin.qq.com 页面”
- `mobile/engine.py:250-260`：拿到数据后没有账号归属校验

**触发条件**：上一篇文章的 webview 没关闭、这次点击没真正打开新文章，20 秒超时 fallback 返回旧页面；或者导航点错、页面停在别的号的文章。

**后果**：`guid` 用当前 slug 生成（`engine.py:64`），旧文章会被存到当前账号名下，RSS 出现串号；`valid` 仍为 True，日志看起来正常。

**修复建议**

`valid` 至少要求：`mid > 0`、`idx >= 1`、`biz` 非空、`url` 含 `mp.weixin.qq.com/s?`；在 `extract` 后增加 `discover.same_name(data['account'], name)` 校验（`account` 取不到时记录警告，不要静默放行）；等待页面的 fallback 也应优先返回新 URL，实在拿不到就判失败而不是用旧页。

### P1-2 首抓遇到“日期取不到”会当成今天

**位置**：`mobile/engine.py:272-278`

`d = pub_date(...)`；`d is None` 时不会进入 `d != today` 分支，直接 `fresh = True`。文章页 `ct` 缺失、格式变化或解析失败时，首抓会把一篇未知日期的旧文入库，并把 `newest_key` 设成它，后续可能把真正的当天文章当成更早。

**建议**：日期未知视为不可判定——记录日志、结束本轮且**不落水位线**（保持空），下一轮重试；不要用“未知=今天”的宽松策略。

### P1-3 主页靠固定 5 次上滑回顶，位置深了会从中间开始解析

**位置**：`mobile/engine.py:158-162`（`for _ in range(5)`，每次约 0.32 屏，总计约 1.6 屏）

微信会记住公众号主页的滚动位置；如果上次停在较深的位置，5 次上滑不一定回到顶部。此时标题栏仍然是账号名（校验会通过），但卡片从时间线中段开始解析，可能漏掉最新文章，或把旧文误判成新文。

**建议**：用“连续两次截图指纹相同”或“顶部出现账号资料区/今天分区”判断到顶，最多滚 10 次；`latest` 也用同一逻辑。`mobile/vision_local.py` 目前没有 `screen_hash`，需要补一个和 `werss/vision.py:62` 对齐的方法。

### P1-4 Web 输入缺少校验：slug 路径穿越、schedule 非法、本机 CSRF

**位置**

- `mobile/web.py:527-533`：`slug` 只查非空和重复，没有格式校验；`schedule` 也没校验
- `mobile/web.py:203`：`FEED / acc['slug'] / 'rss.xml'` 直接拼路径
- `mobile/web.py:368-373`、`439-450`：只按 `client_address` 判断本机，没有 Origin/Content-Type 校验
- `mobile/web.py:78-79`：配置文件非原子写入

**后果**：本机浏览器里的任意网页（或误操作）可以 POST 到 `127.0.0.1:8765`，添加 `slug='../../...'` 的账号，之后以 root 写出目录外的 `rss.xml`；非法 schedule 会让调度器每分钟抛异常；本机 CSRF 能触发抓取/删除配置。

**建议**：提交时校验 `slug` 为 `^[a-z0-9_-]{1,32}$`（与 feed 路由一致）、schedule 为 `^([01]\d|2[0-3]):[0-5]\d$`、name 唯一；拒绝 `..`/`/`；POST 增加 Origin 检查或随机 token；配置写入改临时文件 + `os.replace`，并限制 Content-Length。

### P1-5 RSS 时间戳异常会让任务在入库后失败

**位置**：`werss/rss.py:12-16`（`datetime.fromtimestamp(ts, CST)` 无异常保护）

如果 `ct` 是 13 位毫秒、或者数据库里有异常 `publish_ts`，写 RSS 时会抛 ValueError；此时文章已经 `save`，水位线也已推进，任务却记失败，RSS 保持旧版本，下一轮也不会重建成功，直到手工处理。

**建议**：写 RSS 前校验时间戳在合理范围（例如 2000~2100 年），异常时用空字符串或记录警告；`valid` 也应拒绝明显异常的时间。`store.save` 与 RSS 写入顺序可调整，或让 feed 生成失败不影响“文章已保存”的语义。

### P1-6 配置与抓取记录不是原子写

**位置**

- `mobile/web.py:78-79`：`CONFIG.write_text` 直接覆盖
- `mobile/web.py:132-143`：`RUNS.write_text` 清空重写，且读取不在同一锁内

**后果**：进程被杀/断电时可能留下半个 config.json（下次启动 `load_cfg` 直接 JSONDecodeError，服务无法工作），或丢历史记录；`read_runs` 与 `_append_run` 并发时可能读到半行（当前会跳过坏行，但仍丢一次记录）。

**建议**：所有持久化统一“临时文件 + `os.replace`”；读写共用锁；启动时对损坏 config 做备份并给出明确错误。

### P1-7 `latest` 与 `run_account` 行为不一致

**位置**：`mobile/engine.py:339-418` 对比 `run_account`

- `latest` 的标题校验用 `it.text.strip() == name`，没有用 `same_name`
- 卡片过滤没有“标题碎片包含关系”和“左侧头像”规则
- 没有 `account` 校验
- 失败时抛异常，但 `cmd_test` 没有统一捕获

**后果**：测试功能可能目标号进不去、结果偏少或串号；CLI 输出 traceback。建议抽一个共享的 `open_profile` / `iter_cards`，让两条路径用同一套匹配和过滤逻辑。

### P1-8 “单号总超时”不覆盖导航和返回

**位置**：`mobile/engine.py:150` 的 `deadline` 只在循环和阅读里检查；`find_and_open`、`ensure_home`、`open_subscription_list`、`wait_article_page`、`back_to_profile` 都不接收 deadline

**后果**：导航阶段可能连续 BACK 8 次、每个 tab 两次 OCR、每屏 OCR 数秒，最坏情况可以超过 12 分钟；`run_timeout_min` 只是“循环内软上限”，不是硬保证。若导航卡住，任务会长时间占用唯一的 worker。

**建议**：把 deadline 传进导航层（或用一个可取消的 clock），每个等待/循环检查剩余时间；超时后统一走“未完成、不落水位线、hit_limit=1”。

### P1-9 没有任何自动化测试

**位置**：仓库没有 `tests/` 目录，只有 `config.test.yaml`

水位线、首抓、边界、群发展开、超时都是纯状态机逻辑，完全可以用假 Device/Vision/Store 做单元测试。当前这两个 P0 都是“逻辑看起来对、实际一跑就错”的类型，靠人眼 review 很难兜住。

**建议**：把“给定 (base_wm, 卡片序列, max_n, 中断点) → 保存集合/最终水位线/hit_limit”抽成纯函数，至少覆盖：多群发、同日兄弟篇、max_n 截断、首抓无当天、首抓中途失败、重复卡片、非法数据。M6 验收也要增加这些用例。

---

## 4. P2 与优化空间

### 4.1 性能

1. **每个任务都重新加载 ONNX 模型**：`mobile/web.py:161-166` 的 `_boot()` 每个 job 都调 `set_models`，重建两个 Session。应进程启动时初始化一次，返回同一个 `dev/v/store`；OCR 会话本身是线程安全的只读推理。
2. **状态轮询每次都执行 su + dumpsys**：`mobile/web.py:498` 的 `state()` 每 5 秒跑一次 `LocalDevice().current_activity()`。UI 轮询会持续唤醒 root shell；可以缓存 10~30 秒，或者只在任务运行时刷新。
3. **CDP 每次 evaluate 都新建 socket + WebSocket**：`mobile/cdp_local.py:145-170` 的 `evaluate` 每次握手；一篇文章至少 evaluate 两次（extract + stats），可以按 page 复用连接，或在一次连接里批量执行。
4. **页面枚举重复**：`page_urls`/`wait_article_page` 每次都扫所有 devtools socket；缓存 socket 名，失败时再重扫。
5. **分辨率重复查询**：`LocalDevice.screen_size` 每次都执行 `wm size`，可以在实例内缓存；尺寸在运行期间不会变。
6. **全屏 OCR 每个循环一次**：主循环只需要知道“有没有卡片 / 有没有余下 N 篇”，可以先对列表区域做裁剪；底部「余下」可以只 OCR 底部 15%。这会直接减少 4.9 秒/次的固定成本。
7. **无新文轮次仍然打开 2~3 篇旧文**：可以用列表的日期分区做快速停止：OCR 顶部日期标签（`今天/昨天/10月25日`）+ 数据库里最新文章的日期，如果当前分区早于水位线日期，直接不点开就返回。预计无更新轮次从约 2 分钟降到 30 秒内。

### 4.2 正确性/体验

8. **`余下 2 篇` 中间带空格时解析不一致**：`werss/profiles.py` 的 `META_RE = ^余下\d+篇` 不匹配带空格的 OCR 结果，但引擎用 `startswith('余下')` 能识别；结果是引擎点了展开，卡片确认却可能受影响。统一成正则 `^余下\s*\d+\s*篇$`。
9. **`old_opens >= 6` 是魔法数**：它只看“已收录”次数，不代表已经到边界；在有大量同组重复卡片时会提前结束本轮。建议改成“连续 N 次没有新卡片且没有余下可展开”，并把 N 写进配置。
10. **修改计划时间不会重排**：`accounts_action` 的 `update`（web.py:549-553）只改 `schedule`，不重算 `next_due`；用户当天改时间不会立即生效。修改后应像新增一样重新排下一个未来时间。
11. **按名称查账号不唯一**：`worker_loop` 用 `next(a for a in accounts if a['name']==name)`；添加同名不同 slug 的号时会命中第一个。输入时应拒绝重复 name。
12. **`/api/run` 对空名字/不存在名字也入队**：会先返回 job 再失败，UI 体验差；入队前先校验配置。
13. **UI 属性转义不完整**：`ui.html` 的 `esc` 只替换 `& < >`，不替换单引号；文章 URL 被拼进单引号属性。微信 URL 通常安全，但建议补 `'"`。
14. **死代码/未使用导入**：`mobile/engine.py` 里 `re`、`timedelta` 未使用；`werss/profiles.py` 的 `prev` 变量未使用。清理即可。
15. **日志可观测性**：`runs.jsonl` 单条最多 300 行、`traceback` 只保留 500 字符，足够定位但不利于统计；可以加结构化字段（耗时、打开数、失败阶段），便于以后做趋势分析。
16. **`state()` 的 `device` 字段失败会让整个 `/api/state` 500**：`LocalDevice().current_activity()` 没有 try/except；建议失败时返回空字符串，UI 仍可用。

---

## 5. 文档与实现不一致

| 文档位置 | 代码位置 | 问题 | 建议 |
|---|---|---|---|
| `docs/IMPLEMENTATION.md:653-672` | `mobile/engine.py:302-306` | 9.6 的伪代码在常规分支里立刻 `set_watermark`，和 9.7 的“首抓不推进”原则冲突，也正是 P0-1 的写法 | 改成“本轮固定 base，完成扫描后再落”的伪代码 |
| `docs/IMPLEMENTATION.md:698` | `mobile/engine.py:327-334` | 用 `not hit_limit` 当作“走完一整天”，但中断/返回失败时 `hit_limit` 也为 0 | 引入 `completed` 条件，文档和代码统一 |
| `docs/IMPLEMENTATION.md:659` | `mobile/engine.py:273-277` | 文档写 `pub_date != today` 就停，代码在日期为 None 时当今天 | 明确“日期未知”的处理，建议视为不可判定并重试 |
| `docs/ARCHITECTURE.md:410-412` | `mobile/engine.py:327-334` | 说“走完一整天或抓满上限后才落”，实际任何非 hit_limit 退出都会落 | 按 P0-2 修完后同步更新 |
| `docs/ARCHITECTURE.md:511-512` | `werss/run.py:188,236` | 宣称“共享 werss，改一处两边都生效”；服务器版仍在用旧的 `known_streak` + 旧 `is_new`，没有首抓/边界/两连停逻辑 | 明确“导航/解析共享，抓取状态机仅手机端”；或把服务器版也迁移到同一状态机 |
| `docs/ARCHITECTURE.md:519-520` | `mobile/engine.py:280-306` | 功能清单写“增量抓取完成”，但当前实现跨群发会漏 | 修复 P0 后再标记完成 |
| `docs/IMPLEMENTATION.md:928` | 验收标准 | M6 只要求“第一次 N 篇、第二次 0 篇”，当前有 P0 的实现也能通过 | 增加“多群发一天”“中途失败”“重启”“同组兄弟篇”验收 |

补充：`docs/IMPLEMENTATION.md:806` 写“单号硬上限 12 分钟”，但引擎的导航/返回没有检查 deadline（见 P1-8），文档应改成“循环内软上限”，或修代码让它真正成立。

---

## 6. 建议修复顺序

1. **P0 水位线状态机**（P0-1 + P0-2 一起做）
   - 先用假设备把“多群发/截断/中断/首抓”四个用例写成测试，再改代码；
   - 统一使用 `base_wm + scan_max + completed`，任何未完成退出都不落水位线；
   - 修完后重新验证“无新文 2 分钟、3 篇新文 4 分钟”的耗时没有明显回退。
2. **P1 数据身份与首抓日期**（P1-1、P1-2）
   - 文章校验加 idx/biz/url/account；未知日期不放行。
3. **P1 可靠性**（P1-3、P1-8）
   - 回顶改成“检测到顶”；deadline 贯穿导航。
4. **P1 安全/持久化**（P1-4、P1-6）
   - slug/schedule 校验、Origin/token、原子写。
5. **P1 RSS 与测试**（P1-5、P1-9）
   - 时间戳容错；补齐状态机单测。
6. **P2 性能**
   - 模型复用、CDP 复用、日期快速停止、裁剪 OCR。
7. **同步文档**
   - 先改代码，再改 IMPLEMENTATION/ARCHITECTURE 的水位线章节和验收标准。

---

## 7. 审查边界

- 本次是静态审查 + 隔离状态机模拟；没有在真机上重新跑“多群发一天”的完整链路，也没有跑服务器版。
- 真机行为相关的判断（例如微信是否会在主页记住很深的滚动位置）标为 P1 风险，建议在修复 P0 时顺带实测。
- 没有修改任何代码；P0/P1 的修复需要下一轮实施并回归。

