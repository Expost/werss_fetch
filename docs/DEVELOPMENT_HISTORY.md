> **仓库整理说明（2026-12）**：当前主线是 `apk/`。文中出现的 `mobile/`、`werss/`、`tests/`、`scripts/` 路径属于历史布局，源码已归档到 `backup/phone/`、`backup/server/`、`backup/tests/`，仅作参考。

# werss_fetch — 真机取链 → 公众号 RSS

> 完整项目记录（背景、技术路线、踩坑清单、关键设计）见 **docs/ARCHITECTURE.md**
> 抓取逻辑改动必须补测试：**docs/TESTING.md**（`scripts/test_all.sh`）
> 想自己从头写一遍：**docs/IMPLEMENTATION.md**（分层讲解 + 水位线历史 + 分组状态机 + OCR/CDP 细节 + 里程碑）
> 审查与风险清单（历史记录）：**docs/REVIEW.md**

通过局域网 ADB 驱动一台真实 Android 手机，打开微信、进入指定公众号的历史消息页，
取出文章的**标题 / 发布时间 / 链接**，为每个公众号生成独立的 `rss.xml`。

- 不 root 微信、不 hook、不抓包，纯模拟人手操作
- 现在两套并存：**服务器版**（ADB 驱动手机）与**手机端 App**（Termux 全本地，日常在用）
- 当前进度、数据现状、运维速查见 **docs/ARCHITECTURE.md 第 14 节「当前进度快照」**

## 环境

- 服务器：Debian 12 + adb（已装），Python 3.11
- 手机：Android 10（MoKee）+ root + 无锁屏，与服务器同一局域网
- 微信版本固定，不自动升级

## 一、手机侧一次性准备

在手机里用任意终端 app 执行 `su`，然后运行 `scripts/phone_bootstrap.sh` 的内容
（或把脚本 push 上去后 `sh /data/local/tmp/phone_bootstrap.sh`）。

它会做四件事：adb 常驻 5555（重启后仍有效）、关动画、微信加 Doze 白名单、授权剪贴板 appop。

> Magisk 用户建议把 `com.tencent.mm` 加入 DenyList，避免根检测影响微信功能。

## 二、连接

```bash
adb connect 192.168.2.xxx:5555
python3 -m werss.probe --host 192.168.2.xxx info
```

## 三、采集样本（P0 的核心）

```bash
python3 -m werss.probe --host 192.168.2.xxx watch
```

按提示手动把手机操作到以下 5 个页面，每到一个就回终端按一次回车：

1. 微信首页
2. 搜索结果页（搜到某个公众号）
3. 公众号资料页 / 会话页
4. 历史消息列表页
5. 任意文章正文页

脚本会为每页保存 `samples/<时间>_<标签>/{screen.png, hierarchy.xml, meta.json}`。

## 四、验证 WebView 调试通道

在微信里打开 `http://debugxweb.qq.com/?inspector=true`（可发到"文件传输助手"留作常用入口），
让公众号文章页/历史消息页在前台，然后：

```bash
python3 -m werss.probe --host 192.168.2.xxx cdp
```

能列出 `mp.weixin.qq.com` 的页面就说明这条最快通道可用——之后整屏文章的
`title/date/href` 可以一次读出，不必点击任何文章。

## 五、判定标准

| 结果 | 后续方案 |
|---|---|
| CDP 可用 | 列表页读 DOM，零点击取链，最省事最安全 |
| CDP 不可用，UI 树能读到文章 | 用 uiautomator 定位 + 逐篇"复制链接"（Clipper）取链 |
| 两者都不行 | 截图 + OCR 定位，长按菜单取链 |

## 目录

```
werss/
  adb.py     设备层（不驻留进程）
  cdp.py     WebView 调试通道（含极简 WebSocket 客户端）
  probe.py   P0 采集与诊断 CLI
scripts/
  phone_bootstrap.sh
samples/     采集结果
```

## 后续阶段

- ~~P1 单账号端到端：搜索 → 历史消息 → 取链 → SQLite → rss.xml~~ 已完成（服务器版 + 手机端）
- ~~P2 多账号调度 + 拟人化参数 + 失败自愈~~ 已完成
- ~~P3 长期运行（重连、开机自启、失败退避、抓取记录）~~ 已完成
- 未排期：手机 IP 固定、服务器版状态机迁移、异常告警推送

## 实测记录

### 2026-10-23 首次连通

| 项 | 结果 |
|---|---|
| 设备 | MI 6X (wayne) / Android 10 / MoKee |
| 微信 | 8.0.63 |
| 屏幕 | 1080x2160 @480dpi |
| 网络 | `192.168.2.189:5555` ↔ 服务器 `192.168.2.210`，同一网段 |
| ADB over WiFi | 可用（`device` 状态稳定） |
| 截图 `exec-out screencap -p` | 可用 |
| UI 树 `uiautomator dump` | 可用 |
| WebView 调试 | **可用** |

WebView 调试详情：

```
socket  @webview_devtools_remote_25639   -> com.tencent.mm
/json/version  Browser: Chrome/100.0.4896.127   Protocol-Version: 1.3
WS 握手 + Target.getTargets  调用成功
```

这条通道是通的（走的是 Chromium 内核，不是老 X5），协议版本 1.3，`Runtime.evaluate`
可用。无 H5 页面时 `/json` 返回 `[]`，属于正常空列表，不是故障。

### 已知坑

- `uiautomator dump /dev/tty` 在这台机器上只回显 "UI hierchary dumped to: /dev/tty"，
  拿不到 XML。`Adb.dump_xml()` 已自动回退到 `/sdcard` 再 `cat`。
- `dumpsys window windows` 在 Android 10 上无输出，改用 `dumpsys window`。
- 微信进程 pid 会变，socket 名里的数字就是 pid，必须每次重新扫描，不能写死。
- 设备上有别的 app 也有 devtools socket（如央视频），要按 `Android-Package` 过滤。
- **微信清数据/迁移后 inspector 开关会丢**：socket 还在，但 `/json/version` 回 `Chrome/100`
  且 `/json/list` 恒空。重新在微信里打开 `debugxweb.qq.com/?inspector=true`。
  连续 3 次拿不到文章页时新代码会直接报错退避，不再无限补跑。
- **手机处于通话中（InCallActivity）时不要驱动 UI**，先检查前台 Activity。

### 待验证（需要手机在手）

1. 打开公众号历史消息页后，`/json` 能否列出该页面
2. `Runtime.evaluate` 能否读出列表里每篇文章的 `title / date / href`
3. 若 CDP 读不到，`uiautomator` 的 UI 树里有没有文章节点


### 2026-10-23 第二轮：三条识别通道逐一验证

**结论：UI 树路线判死，OCR 可用但慢，CDP 待开关打开。**

| 通道 | 结果 | 证据 |
|---|---|---|
| uiautomator / 无障碍 | **不可用** | 微信首页、公众号资料页、WebViewUI 三种页面 dump 出来都只有 1 个 0x0 节点（`bounds="[0,0][0,0]"`）。微信主动屏蔽无障碍树，且新版页面大量使用 Flutter。 |
| 截图 | 可用 | `exec-out screencap -p` 得到 400KB+ 真实画面，未设 FLAG_SECURE |
| OCR (RapidOCR) | 可用但**慢** | 1080x2160 单帧 **16 秒**（服务器 Celeron N2940 / 4 核 / 无 GPU）。识别质量很好，公众号名、文章标题、时间全部准确 |
| CDP | 通道在，但**当前没有页面** | `/json/version` 正常，但 xweb 进程（`com.tencent.mm:xweb_*`）没有 devtools socket，说明 inspector 开关处于关闭状态 |

**intent 直开网页失败**：`am start -n com.tencent.mm/.plugin.webview.ui.tools.WebViewUI --es url <url>`
能拉起 Activity 且不报错，但页面全白（截图平均亮度 252/255），`-d` 和加 `webview_type` 参数均无效。
所以不能靠 intent 打开 `debugxweb` 开关页，**必须人工点一次**。

### 由此确定的架构（改动）

- 导航：**模板匹配 + 固定坐标锚点**（分辨率/版本固定），毫秒级；OCR 不参与逐帧循环
- 列表读取：优先 **CDP**（秒级、零点击）；拿不到时才用 OCR（每帧 16s，且要裁剪到列表区域）
- 状态校验：小区域像素指纹对比，替代 UI 树断言
- 中文输入：`input text` 不支持中文，需 ADBKeyboard 或剪贴板粘贴


### 2026-10-23 第三轮：端到端打通

打开 inspector 后（微信内点 `debugxweb`），内核从 Chrome/100 变成 **Chrome/142 (XWEB/1420283)**，
CDP 立刻可用。

**完整闭环已验证**：

```
点开文章卡片
  -> Activity: com.tencent.mm/.plugin.brandservice.ui.timeline.preload.ui.TmplWebViewMMUI
  -> /json 出现 mp.weixin.qq.com/s?__biz=...&mid=...&idx=...&sn=...
  -> Runtime.evaluate 拿到：
     title         别撕粘连的洗衣凝珠：有人撕完，视力只剩0.06
     publish_time  2026年10月16日 16:00
     account       果壳
     author        悲催的铊宝宝
     biz/mid/idx   MTg1MjI3MzY2MQ== / 2652379604 / 1
按返回键 -> 回到 ContactInfoUI，page target 消失
```

也就是说 **RSS 需要的三个字段（标题/发布时间/链接）一次拿全，不用点"复制链接"、不用剪贴板**。

### 页面性质（决定路线）

| 页面 | 实现 | 识别方式 |
|---|---|---|
| 微信首页 / 通讯录 | 原生 | 模板匹配 + OCR |
| 公众号主页（ContactInfoUI） | 原生 + Flutter | **只能 OCR / 模板匹配，无 CDP** |
| 文章正文（TmplWebViewMMUI） | XWeb | **CDP 全量可用** |
| 订阅号消息流（BizFlutter...） | Flutter | OCR |

关键取舍：**列表页必须点开每篇才能拿链接**（主页是原生的，没有 DOM）。
所以 P1 的循环是"点卡片 → CDP 取数 → 返回"，而不是"读列表 DOM"。

### 待确认

- inspector 开关是否在微信重启后保留。若不能保留，每天第一次运行需要人工点一次链接，
  这会让"全自动"打折扣，需要找持久化方案（root 改配置或开机自动点一次）。


## P1 现状（2026-10-23 跑通）

```bash
# 单号（当前已在公众号主页时）
.venv/bin/python -m werss.run account 果壳 --slug guoke --max 4

# 单号（自动从通讯录导航过去）
.venv/bin/python -m werss.run account 果壳 --slug guoke --open

# 全部账号
.venv/bin/python -m werss.run all
```

实测结果：从通讯录找到「果壳」→ 进会话 → 进主页 → 识别卡片 → 点开 → CDP 取数 →
拟人化停留 → 返回 → 落库 → 生成 `feed/guoke/rss.xml`，一次跑通。

### 已经踩平的关键点

| 问题 | 解法 |
|---|---|
| UI 树为空 | 全链路改用 OCR + 坐标点击 |
| 列表页是原生、没有 DOM | 必须点开每篇才能拿链接 |
| 一次群发多篇（mid 相同 idx 不同）| 水位线用 **(mid, idx)**，不是单个 mid |
| 「作者精选」挡在时间线前面 | 只扫时间线日期头以下的卡片，避免提前停止 |
| 从公众号列表点进去是会话页不是主页 | 会话页右上角 (0.935w, 0.065h) 才是主页入口 |
| 列表可能停在上次位置 | 每次先盲滑到顶再往下找 |
| 中文输入不可用 | 全程不需要输入，走列表找号 |
| 文章链接带 session 参数 | `clean_url()` 只保留 `__biz/mid/idx/sn/chksm` |

### 目录

```
werss/
  adb.py        设备层
  cdp.py        WebView 调试通道（自带极简 WS 客户端）
  ocr.py        RapidOCR 封装
  vision.py     截图 / OCR / 点击 / 滚动
  profiles.py   公众号主页 OCR -> 卡片列表
  article.py    文章页取数 + 拟人化阅读
  discover.py   通讯录 -> 公众号 -> 主页 的导航
  store.py      SQLite
  rss.py        RSS 2.0 生成（原子替换）
  run.py        CLI
```

### 还没做

- **调度**：目前靠手动/cron 调 `all`，还没有带抖动的时间表
- **inspector 持久化**：微信重启后是否需要重新点 `debugxweb` 还没验证
- **多账号实测**：配置里只有果壳一个号，十几个号的批量跑还没试
- **卡片位置校验**：文章返回后如果列表重排，按旧坐标点可能点错（目前靠滚动位置保持）


### 2026-10-23 第四轮：inspector 持久性验证

`am force-stop com.tencent.mm` 后重启微信，**没有再次点 debugxweb**，直接打开一个 WebView：

```
after restart (无 webview):  无微信 socket
打开 WebViewUI 之后:
  webview_devtools_remote_31588  com.tencent.mm  Chrome/142.0.7444.173  Protocol 1.3
  webview_devtools_remote_31154  com.tencent.mm  Chrome/142.0.7444.173  Protocol 1.3
```

**结论：inspector 开关写在微信配置里，跨进程重启保留。** 只需人工开一次，
之后每日任务不需要任何手动操作。（手机整机重启理论上也一样，因为存在应用数据目录。）
**但清数据/数据迁移/恢复微信后会丢**（2026-11-27 发生过，见第十五轮），需要重新打开一次。

同时发现：微信会起 **两个 xweb 进程**（privileged / sandboxed），文章页可能落在任意一个上，
所以 `_cdp_ready()` 改成把所有 socket 分别 forward 到 9300~9303，`page_list()` 扫全部端口。
只 forward 第一个会在某些时刻找不到页面。


### 2026-10-23 第五轮：重启验证 + 三个回归

重启后整条链路复跑，暴露并修掉三个 bug：

1. **主页会记住滚动位置** —— 上次停在中途，下次就从那里开始，顶部的新文章被漏掉。
   现在进主页先盲滑回顶（起点必须落在可滚动列表区，不能落在顶部固定的大卡片上）。
2. **"时间线偏低就上滑" 过度激进** —— 卡片在 72% 高度也触发上滑，把最新的那篇顶出了屏幕。
   改成只有"整屏只剩一张卡片且贴底"时才滑。
3. **两个 xweb 进程** —— 只 forward 第一个 socket 会找不到文章页。改成全部 forward，
   `page_list()` 扫 9300~9303，`wait_article_page` 也不再写死端口。

修完复跑：从顶部开始、按 mid+idx 正确判定新旧、连续命中即停。


## 调度

每个号有自己的计划时间，实际执行时间 = 计划时间 ± 抖动；不再按天跳过：

```yaml
jitter_min: 90        # 计划时间前后随机 ±90 分钟
# 不再按天跳过；每个时段都会排期
max_delay_hours: 6    # 错过计划超过 6 小时就顺延到明天，避免半夜集中刷
retry_minutes: 30     # 失败后多少分钟重试
gap_min/gap_max       # 一个号结束后，下一个号开始前随机等待的秒数范围
```

抖动量由 `md5(slug + 日期 + 时段)` 决定，所以**同一天多次 tick 算出来的时间是固定的**，
不会因为定时器每 10 分钟跑一次而漂移。

```bash
python -m werss.scheduler status     # 看每个号的下次时间和水位
python -m werss.scheduler tick       # 执行到期的号（幂等）
python -m werss.scheduler tick --dry-run
python -m werss.scheduler reset 果壳  # 强制立即到期，用于调试
```

### 装成 systemd timer

```bash
./scripts/install_systemd.sh
systemctl list-timers werss-tick.timer
tail -f runs.log
```

定时器每 10 分钟唤醒一次 `tick`。tick 是无状态的：进程崩了、机器重启了都不用管，
下一次 tick 会自己接着算。并发用 `werss.lock` 上的 flock 挡住——上一次还在跑时，
新的 tick 直接退出，不会两个进程抢手机。

### 补跑逻辑

一次群发多篇、或者积压较多时，单次 `max_per_run` 抓不完。此时 run 会输出
`RESULT new=N hit_limit=1`，调度器读到后安排 20~50 分钟后再来一轮，直到抓干净为止。
这也是为什么"偶尔晚跑/补跑"不会漏文章——水位线会让下一次运行把欠的补上。


### 2026-10-23 第六轮：调度 + 多账号导航

**加了调度器**（`werss/scheduler.py`）：

- 每个号独立计划时间，±`jitter_min`（默认 90 分钟）抖动，抖动量由 `md5(slug+日期+时段)` 决定——同一天多次 tick 结果稳定
- 不再按天跳过；每个时段都会排期（该行为后来已移除）
- 错过计划超过 `max_delay_hours` 就顺延到明天，避免半夜集中刷
- 单次抓不完（`RESULT ... hit_limit=1`）会在 20~50 分钟后自动补跑
- tick 无状态 + flock 互斥，可以安全地挂在 systemd timer 上每 10 分钟跑一次

**导航优化**：公众号列表按拼音排序、可达几十个号，逐个下滑找太慢。现在用右侧
A-Z 索引条直接跳：用 OCR 到的 A 和 # 的 y 坐标线性插值定位目标字母，避开了
OCR 把 H 认成"工"、把 O 认成"0"的问题。跳过去之后再 1~2 屏 OCR 就能找到。

**两个新 bug**：

- `ensure_home()` 只会按返回键，从桌面/别的 App 退不回微信首页。现在退不回去就
  `am start -n com.tencent.mm/.ui.LauncherUI` 直接拉起。
- 主页日期分隔符还有「星期三」这种写法，正则没覆盖，会被当成文章卡片去点。
  另外同一篇可能被 OCR 成两种标题而重复点开，现在按 mid 去重。


### 2026-10-23 第七轮：五号全量实测

`werss.run all` 连跑 5 个号，5/5 完成。共发现 5 个 bug，全部修复。

| # | 现象 | 根因 | 修复 |
|---|---|---|---|
| 1 | L先生说 抓到了丁香医生的文章，且不报错 | 导航失败时页面仍是上一个号的主页，`PROFILE_ACTIVITY` 判断直接通过 | 进页面后 OCR 校验标题栏是目标账号名，不符则 exit 4；`guid` 加上 slug，杜绝跨号撞车静默丢数据 |
| 2 | 丁香医生 首屏解析不到卡片 | 主页列表异步渲染，滑到顶后立刻截图是空白 | 空屏不消耗 screens 预算，最多重试 3 次，且滑到顶后等 2s |
| 3 | 文章标题为空、时间为空 | 不同账号的正文模板 selectors 不一样；`#publish_time` 有时是"3小时前"/"10月22日" | 多选择器兜底 + `og:title`；用页面全局 `ct` 取精确时间戳；解析相对时间；最后用 OCR 卡片标题兜底 |
| 4 | `WebSocket 连接已关闭` | 微信会主动掐掉 devtools 连接 | 取数失败后换 target 重试一次 |
| 5 | 同一篇被连续打开 4 次 | 大图卡片整块都是热区，点不同位置都打开同一篇 | 连续 2 次重复 mid 就换屏 |

**实测数据**（`ct` 验证：某篇 `ct=1791466200` 对应 2026-10-08，与页面显示一致）：

```
chaping      items=2   差评X.PIN
dingxiang    items=1   丁香医生
guoke        items=3   果壳
lxiansheng   items=1   L先生说
yuenv        items=1   越女事务所
```

五个 feed 全部通过 XML 解析，标题、pubDate 正常。

耗时：单号约 3 分钟（OCR 占 70%），5 个号 16 分钟。


## 取最近 N 篇（临时查询）

```bash
python -m werss.run latest 越女事务所 --count 5 --open
python -m werss.run latest 越女事务所 --count 5 --open --json
```

不读水位线、不落库、不动 RSS，纯粹把最近 N 篇的标题/时间/链接打出来。
`--open` 会先从通讯录导航过去；不加则要求当前已经在目标公众号主页。

### 顺带修的三件事

1. **手机会睡**：调 `_connect()` 时先 `input keyevent 224` 唤醒 + `wm dismiss-keyguard`，
   并把 `screen_off_timeout` 拉到 30 分钟。之前一次夜间执行就是因为 Doze 直接失败。
2. **悬挂按钮/广告位被当成卡片**：加了 `_plausible()` 过滤——标题短于 6 字、
   中心点在屏幕右侧 15% 以内、纯 ASCII 的都丢掉。
3. **CDP 连接被掐**：`latest` 也补上了换 target 重试；连续 3 次失败才中止。


### 2026-10-24 第八轮：拟人化重做（滚动模型）

之前的问题：进文章不往下翻、列表一下滑半屏像甩出来的。重做后：

**列表滚动（`vision.scroll_list`）**
- 每次只走 0.28~0.42 屏，拖动时长 800~1200ms（慢拖，不是甩）
- 每次之后停 1.8~4.2 秒"看一眼"
- 实测：两次滚动内容位移 1342px ≈ 0.62 屏，耗时 10.2 秒

**正文阅读（`article.humanized_read`）**
按阅读深度建模，而不是"随机滚两下"：

| 概率 | 行为 |
|---|---|
| 50% | 读到底（滚到文末，最后用 `scrollY` 校正，最多补 4 下） |
| 30% | 读 45%~85% |
| 20% | 只扫开头（不感兴趣） |

- 每步走 0.62~0.80 屏，280~520ms（比列表快，带一点惯性）
- 10% 概率往回划一点，像没看清
- 停留时长按字数算，滚动间隙分摊

**踩到一个隐蔽的单位 bug**：页面里的 `scrollHeight`/`innerHeight` 是 CSS 像素，
adb 滑动是物理像素，中间差 devicePixelRatio（这台机 3 倍）。不换算的话，
计划滚 9 屏实际只走了 3 屏——第一次测试读了 120 秒只到 55% 位置，就是这原因。
修完实测：1360 字的文章读了 105 秒，最终位置精确到文末（ratio 1.0）。

**`latest` 现在也走正文阅读**，想快就用 `--fast`（只取数，不在正文停留）。


### 2026-10-24 第九轮：滚动参数去规律化

之前虽然用了 `random.uniform(0.28, 0.42)`，但**区间固定 + 均匀分布**，样本一多就看得出
"每次都差不多，而且每次都停"。改成三重随机：

1. **距离用混合分布**（重尾）：60% 小幅、28% 中幅、12% 大步。人手就是这样，
   大部分时候小幅度挪，偶尔一把拉很远。
2. **拖动时长由速度反推**，不再写死区间。速度取对数正态（列表中位 950px/s，正文 1500px/s），
   再叠 6%~12% 的"不耐烦甩一下"（速度 ×1.8~3.2）。
3. **停顿由内容量推出**：这一屏读了多少字 / 本篇的阅读速度（8~22 字/秒，每篇不同），
   再加 7% 概率走神 2~8 秒、8% 概率回划一点。

实测采样（同一台机、同样的列表）：

```
列表：(809,341) (1025,1417) (584,531) (366,574) (438,295)
      (231,193) (1072,653) (446,494) (1114,1800) (339,194)
正文：(910,496) (2077,1151) (1711,1547) (896,516) (2011,1800)
      (1645,1277) (1674,710) (1246,568) (2049,1094) (1730,1390)
```

距离 231~2077px、时长 193~1800ms，没有可辨认的周期。

另外给每篇加了**时间预算**（`min(dwell_max, max(18, 字数/12))`），
否则采样到小步长时会一路读下去。实测 1360 字读到底用了 125.8 秒，位置 ratio=1.0。


### 2026-10-24 第十轮：节奏调快

反馈："尾部停留太久、每步等太久、整体太慢"。三处调整：

1. **到尾部不再久留**：读完后的停顿从 1.2~3.0s 降到 0.6~1.4s，退出前的收尾从 0.6~1.8s 降到 0.3~0.9s。
2. **每步等待上限压到 4.5 秒**，走神从 2~8s 降到 1~4s，概率 7%→5%。
3. **阅读速度基准提高**：`dwell_per_char` 0.04 → 0.025（约 40 字/秒），预算按
   `字数 × 0.025 × 1.15` 封顶，并且在每次 sleep 后也检查 deadline（之前只在循环开头检查，
   会超出预算一截）。

列表的停顿分布也一起收窄：中位从 2.4s 降到 1.6s，长停顿从 5~16s 降到 3~8s，概率 20%→12%。

实测同一篇 1352 字的文章：

| | 改前 | 改后 |
|---|---|---|
| 读到底耗时 | 92.4s | **47.6s** |
| 终点位置 | ratio 1.0 | ratio 1.0 |

`dwell_per_char` 是配置项，想更慢可以调回去。


### 2026-10-24 第十一轮：返回后校验 + 卡片识别收紧

**问题**：从文章返回主页时，微信会把列表恢复到略有偏差的位置。之前复用旧坐标，
点下去会命中隔壁卡片，导致同一篇被打开两次、还夹着几篇白开（3 篇文章点了 8 次）。

**做法**：
1. `vision.screen_hash()` —— 去掉状态栏和底部导航后，把整屏缩到 24×32 灰度再二值化，
   得到一个 768 bit 的指纹。比对只要几十毫秒。（2026-11-29 已改为逐像素摘要，避免指纹碰撞漏扫，见第十七轮）
2. `cmd_account`：每篇点开前比一次指纹，变了就重新识别本屏（最多 3 次）。
3. `cmd_latest`：干脆改成**每篇都重新识别再点**——篇数少，20 秒 OCR 换来坐标永远新鲜，
   比"复用坐标 + 事后补救"稳得多。
4. 标题去重改成**去掉标点再比**：同一篇的标题两次 OCR 可能差一个问号
   （`显贵？` / `显贵?`），按原字符串去重会漏。

**另外**：卡片识别现在要求后面必须跟"阅读N赞M"。封面图里的水印文字（如"中国裁判文书网"）
也会被 OCR 认出来，以前会被当成文章点，现在直接丢掉。


### 2026-10-24 第十二轮：导航去掉多余滚动

**问题**：进公众号列表后先盲滑 8 次到顶，再点索引字母。既然索引条是**固定悬浮**的，
任何滚动位置都能点，那 8 次上滑完全是浪费——真实用户就是直接点字母。

**改动**：
1. `find_and_open()` 不再滑到顶：OCR 一次 → 点首字母 → OCR 确认。
   只有索引条没识别出来（OCR 失败）才退回滚动查找。
2. 顺手把「通讯录 → 公众号」这一行也改成固定坐标直点（这个版本 + 分辨率下位置固定），
   点不中再退回 OCR，省掉一次 20 秒识别。

导航耗时 1m49s → 1m29s（其中还包含一次账号校验 OCR）。

### 2026-10-25 第十三轮：可切换的 OCR 后端

配置里加了一项：

```yaml
ocr:
  backend: lite   # rapid = RapidOCR（准）/ lite = 纯 numpy（快一倍）
```

同一张 1080×2160 截图：

| 环境 | 后端 | 耗时 | 与 RapidOCR 的一致率 |
|---|---|---|---|
| 服务器 | rapid | 19.1s | — |
| 服务器 | **lite** | **10.1s** | 26/29（差的三个是状态栏网速和话题标签） |
| 手机 Termux | lite | 4.9s | 同上 |

lite 的取舍：连通域 + 轴对齐框代替 minAreaRect，去掉方向分类，字表从模型 metadata 读
（注意 metadata 里没有 blank，class k 对应 chars[k-1]）。


### 2026-10-25 第十四轮：lite 后端全量回归

五个号跑通，但过程中暴露两个基础设施问题：

1. **WiFi 掉线**：ping 出现 40% 丢包、RTT 抖动到 575ms，adb 报 `error: closed`，
   一轮任务直接死在第二个号上。
   - 代码侧：`Adb._run()` 加了断线自动重连 + 最多 3 次重试
   - 设备侧：`iw dev wlan0 set power_save off`、`stay_on_while_plugged_in 7`
2. **devtools forward 失效**：微信会为新页面起新的 xweb 进程，进账号时建的 forward 指向的
   旧进程已经不在，表现为"卡片点了没反应"。
   - 修法：`wait_article_page` 失败后重新扫描 socket 并 forward，再等一次

修完复跑：差评 / 越女 / 丁香 三个原本全部失败的号都正常了。

| feed | 条数 | 最新 |
|---|---|---|
| guoke | 4 | 10-25 12:00 |
| dingxiang | 2 | 10-25 11:55 |
| chaping | 3 | 10-25 00:00 |
| lxiansheng | 1 | 10-22 |
| yuenv | 1 | 10-22 19:06 |


### 2026-11-29 第十五轮：抓取空转（inspector 丢失 + 无限补跑）

现象：从 11-27 起，每个号每 20~50 分钟自动跑一轮，`runs.jsonl` 保留的 32 小时有 208 条
（约 150 条/天），全是「新增 0 篇 · 未扫描完」，水位线不动；最后一篇成功入库是 11-27 10:03。

**根因 1（环境）**：微信 WebView 调试开关被重置。手机上前台明明是文章页，但：

```
微信 socket  /json/version -> Chrome/100.0.4896.127（AOSP WebView，不是 XWeb 142）
             /json/list    -> []
/proc/net/unix 里没有 xweb 进程的 devtools socket
```

微信版本没变（8.0.63 / lastUpdateTime 2025-09-14），但 `files/mmkv/` 大量文件 mtime
正好是 11-27 10:03 → 微信数据被重写/迁移，inspector 开关丢失。**需要在微信里重新打开
一次 `http://debugxweb.qq.com/?inspector=true`。** 本次用
`am start ...WebViewUI --es url ...` 尝试（白屏），随后 xweb socket 变为 Chrome/142、
`mobile.cli test` 成功取到链接——即已恢复；但该 ADB 路径未复现验证，稳定做法仍是手动打开。

**根因 2（代码）**：一次页面失败就 `unresolved=True` 撤销完成 → 返回 `hit_limit=1`；
web 层 `_plan_next` 只看 `hit_limit`，不管有没有进展都 20~50 分钟重排；任务又被记「完成」
并清零失败计数 → 无限空转，通道挂着时也永远停不下来。

修复：

1. `engine.run_account`：连续 3 次点开都拿不到文章页、且本轮一张页面都没拿到 → 直接返回 error
   （提示检查 inspector），不再耗完所有卡片。
2. `web.py`：未扫描完且 0 新增时不再一律重排；先看是否一张文章页都打不开——是才走失败退避
   （30 分钟，连续 3 次顺延到明天，UI 标红）。第十七轮进一步收窄为只有
   `page_fails>0 且 pages_ok==0` 才退避，通道正常但没新增/有文章没确认仍 20~50 分钟补跑。
3. 「库内 N 篇」改用 `count()`，不再显示被 limit=50 截断的数字。
4. 回归测试从 10 个加到 12 个。
5. **通道失效提醒**：连续点开拿不到文章页时，Web UI 顶部出现持久红色横幅（`alert.json`，
   含重开 inspector 的步骤），同时振动三组 + 白灯闪；首次立即提醒，持续失效每 3 小时再提醒一次；
   任何一次成功打开文章页后自动消失。APK 里 Python 通过显式广播交给 NotificationReceiver 发通知；前台服务只保留一条低优先级运行状态通知。
   另有 3 个提醒逻辑用例，测试合计 28 个（18 水位线/严格模式 + 3 提醒 + 7 性能/视觉，见第十七轮）。


### 2026-11-29 第十六轮：性能优化（实测数据）

本机（1080×2160 / Termux / lite OCR）实测：

| 操作 | 耗时 |
|---|---|
| 全屏 OCR | 4.2s |
| 裁掉顶/底再 OCR | 3.9s（几乎不变：检测固定缩到短边 736，裁图省不了） |
| `screencap -p` | 1.17s |
| `screencap` raw | 0.30~0.41s |
| `su -c true` | 52ms |
| `dumpsys activity` | 74ms |
| `wm size` | 96ms |

按“实际流程”改了 6 处：

1. **手机截图改 raw**（16 字节头 + RGBA），失败退回 PNG。每屏省 ~0.8s。
2. **整屏 OCR 结果按逐像素摘要缓存**：打开文章返回、点开失败返回后，列表通常是同一屏，
   直接复用 OCR（省 4.2s/次）。只在画面逐像素完全一致时复用，避免指纹碰撞漏卡片。
3. **卡片去重改 `(屏幕摘要, 纵向位置)`**：不再用“包含/归一化相等”，相似标题的另一篇不会被误判成
   已点过；同一篇 OCR 抖动重复点开由 `seen_key` 兜底。
4. **已收录卡片占满一屏时不再当“空屏”**：按普通滚动处理，避免一把翻大半屏漏掉新文。
5. **导航捷径**：停在公众号主页时，两次 BACK 直接回公众号列表（主页→会话页→列表），
   不再绕 首页→通讯录→公众号。
6. **CDP socket 列表 1.5s 缓存 + `/json` 超时 1.2s**：`wait_article_page` 不再每 0.5s
   起一个 `su` 去扫 `/proc/net/unix`；超时留足余量，慢响应不丢页面。
   另外 `read_article` 复用 `extract` 已拿到的 chars/scroll_h/view_h，少开一次 CDP 连接。

同一组 2 篇（果壳，临时库，`max_n=2`）的实测对比：

| | 改前 | 改后 |
|---|---|---|
| 总耗时 | 113.0s | **95.0s** |
| OCR 次数 | 9 | 8 |
| 打开页面次数 | 3（同一篇被重复点开 1 次） | 2 |

> 这是速度测量。第十七轮改成默认严格模式后，无新增的一轮会多开几篇边界旧文；
> 速度不再是优先项，稳定性优先。

**仍未做（可选）**：

- 常驻 root shell：`su` 每次 52ms，一轮 100+ 次命令 ≈ 5~10s；要处理超时和二进制管道，风险高。
- 积压时压缩拟人阅读：新文 6~60s/篇，追 10 篇就是几分钟；可加配置（例如 backlog 时只读 10~15s）。
- 单页复用一个 CDP WebSocket：目前每次 evaluate 都重新握手，约 0.1~0.5s/篇。
- `det_side` 736→640 需实测识别率，可能再省 0.5~1s/屏。
- 服务器版 `werss/run.py` 仍是旧状态机 + PNG 截图，未同步。


### 2026-11-29 第十七轮：稳定性优先（默认严格模式）

需求明确：**不追求速度，核心是一篇不拉。** 因此把“可能漏抓”的捷径都改为“多开一篇确认”。

1. **默认严格模式**：`skip_known_titles` 默认 `false`，所有候选卡片都点开确认 mid/idx，
 不再按标题命中就跳过。只有手动设 `true` 才启用旧的按标题跳过（更快但可能漏）。
2. **边界放宽**：有新增时连续 2 篇更早即停；**本轮还没有新增时放宽到 6 篇**，首抓同样。
 防止顶部多篇置顶旧文把时间线挡在后面，导致提前收工、新文永远抓不到。
3. **到顶/到底/OCR 缓存改用逐像素 blake2b 摘要**：24x32 二值指纹可能把“滚到中间”和
 “到顶/到底”判成同一屏，一旦误判就会少扫；逐像素摘要只有画面完全没变才相等。
4. **卡片去重**：同一屏用 `(屏幕摘要, 纵向位置)` 去重；最近打开文章的标题片段只做候选排序
   和当前屏屏蔽，不做全局相似跳过。相似标题的另一篇不会被直接跳过。
5. **无进展退避只在“一张文章页都打不开”时启用**：通道正常但没新增/有文章没确认，
 仍按 20~50 分钟补跑，不能把一篇文章拖到第二天。
6. **`/json` 超时恢复 1.2s**：慢响应不再因为 0.6s 超时被丢一次轮询。
7. **认不出卡片也只小步翻**：取消连续两轮空屏后的 70~80% 大跳，避免整屏封面后面的新文
   被一次跳过；宁愿多滚几次，到底仍然靠逐像素摘要判断。

代价：无新增的一轮最多多点 6 篇边界旧文；按标题跳过只作为可选速度模式。
回归测试 28 个（18 水位线/严格模式 + 3 提醒 + 7 视觉/导航）。
真机验证：严格模式 + 逐像素到顶判断正常，单篇抓取 47.5s，水位线按预期保持不变
（`max_n=1` 未完成，不推进）。

**仍未做（稳定性相关）**：

- 边界 6 篇仍是启发式上限，不是数学保证。更彻底的做法是解析日期头后按“日期严格早于水位线”
才跳过；但微信的置顶/合集结构需要实机样本再校准。
- `skip_known_titles: true` 的旧模式仍有“标题相似误判”的风险，只建议在人工确认某号标题风格稳定时开。
- 服务器版 `werss/run.py` 仍是旧状态机，未同步严格模式。


### 2026-11-30 第十八轮：GitHub 自动发布 + 去重补丁

需求：手机抓完直接提交到 `git@github.com:Expost/wxrss.git`。

**手机环境**

- Termux 的 `pkg`/`apt` 以 root 运行被禁止，且 `com.termux` 这个 UID 解析外网域名失败（root 正常）。
  因此用 root 从 Termux 仓库下载 `git_2.56.1_aarch64.deb`，`dpkg-deb -x` 到 `$PREFIX`
  （`libcurl/libexpat/libiconv/openssl/pcre2/zlib/less` 已齐）。
- 复制本机 `~/.ssh/id_rsa`（无 passphrase，已授权为 `Expost`）到手机 `~/.ssh/id_rsa`。
- `~/.ssh/config` 指向 `ssh.github.com:443`；仓库 `core.sshCommand` 用
  `env -u LD_LIBRARY_PATH /system/bin/ssh ...`（Termux 的 libssl 会遮蔽系统 ssh 的 libcrypto）。
- 克隆到 `~/wxrss`，远端 `main`。

**发布逻辑（`mobile/publish.py`）**

- 每次成功抓取写 `feed/<slug>/rss.xml` 后，映射到 `<公众号名>.xml`；
- `git pull --rebase --autostash` → 去掉 `lastBuildDate` 后比较内容 → 无变化不提交；
- 有变化则复制 + `commit "update rss: <name>"` + `push origin main`；
- 发布失败只写日志，不影响抓取；本地提交保留，下一轮 `pull --rebase` 后一起推；
- 开关：`config.json` 的 `publish_enabled`（默认 `true`）。

**已推送**

- `543ed43` 初始 5 个源（果壳 / 丁香医生 / 差评X.PIN / L先生说 / 越女事务所）
- `60f13df` 果壳
- `5ffa8bc` 差评X.PIN
- 远端另外 14 个源的文件保持不动。

**去重补丁（真机暴露）**

打开文章后列表的阅读数会变，整屏摘要随之变化，按 `(屏幕摘要, 位置)` 去重会失效，
同一篇被反复点开。现在：

1. 同一屏 `(屏幕摘要, 纵向位置)` 去重；
2. 最近 3 篇的标题片段只把候选排到后面，有正常候选先点正常；
3. 确认重复后，在当前屏屏蔽该卡片标题，向下滚动/展开即解除。

不会因为标题相似直接跳过；最坏情况是 OCR 标题抖动时多开几次确认，但不会跳过或丢文章。真机验证：`果壳` 新增 2 篇并发布成功；
`差评X.PIN` 新增 1 篇并发布成功；回归测试 28 个。


### 2026-12-01 第二十轮：按更新(mid)分组，去掉所有启发式跳过

这轮只改“抓哪些、什么时候算抓完”，不动卡片下滑、点开、取数、去重、导航。

- **同一 mid 为一组**：一次群发可能多篇（idx 不同）。组内出现的卡片全部确认过才算完整。
- **首次初始化**：`prefix_mid=0 && init_floor_mid=0` 时，从最新一组完整抓到第 3 组，
  第 4 组第一张卡只打开确认边界、不入库；初始化后 `prefix=第1组mid`、`floor=第3组mid`。
- **日常增量**：完整组且 `mid > prefix` 继续向下；`mid <= prefix` 到达上次完整前缀就停，
  并把 prefix 推进到本轮第一组。组不完整、超时、页面/取数失败 → 本轮未完成，prefix/floor 都不动。
- **删除单轮篇数上限**：没有 `max_n`/`max_per_run`，只受 `run_timeout_min`（默认 12 分钟）限制；
  也不再按“抓满 3 篇”安排补扫。
- **删除标题/日期/旧水位线判定**：所有候选卡片都点开确认 mid/idx；标题只用于候选排序和当前屏屏蔽。
  置顶旧文、昨天文章、标题抖动都不再影响边界。
- **状态列**：`accounts` 增加 `prefix_mid`、`init_floor_mid`，启动时自动迁移旧库。
- **测试**：`tests/test_watermark.py` 改为 9 个组状态用例（首抓 3 组、首抓不足 3 组、日常到前缀、
  日常到底、组不完整、首卡失败、通道熔断、已知组仍点开、同屏位置去重）。
- 手机 `config.json` 去掉 `max_per_run`；`run_timeout_min` 保持 12。

> 关键区别：旧代码的“完成”依赖连续几篇更早/当天日期/标题命中，任何一环抖动都会永远
> “未扫描完”；现在只认“这一组有没有没确认的卡片”，可判定、可重试，不会因旧文数量或置顶结构漏新文。
>
> 真机验证（差评X.PIN，2026-12-01 00:21~00:32）：首次初始化打开 14 篇、新增 5 篇，
> `prefix=2654711577`、`floor=2654711169`，9 分 04 秒完成并发布成功；下一次执行按跳过规则排到 12-03。

### 2026-12-01 第二十一轮：全文进 RSS + 图文消息短标题

- `werss/article.py` 的 `JS_EXTRACT` 增加 `#js_content` 正文（`content_text` / `content_html`），
  图片懒加载的 `data-src` 统一换成绝对 `src`，并移除 script/style/iframe。
- `articles` 表新增 `content_html`；旧库启动自动 `ALTER TABLE`。
- RSS 增加 `xmlns:content` 和 `<content:encoded><![CDATA[...]]></content:encoded>`；旧行还没有正文时，
  若标题其实是被误存的正文，会把这段放进 content，同时标题变短。
- **图文消息无标题**：`#activity-name` 不存在、`og:title` 是整段正文（L先生说实测 1020 字）时，
  不再把正文当标题。标题改为「`[图文] ` + 正文首句（≤60 字，优先句末标点截断）」；
  正文也为空时退化为「`[图文] 公众号 MM-DD 图文消息`」。
- 已入库的旧文章：下次被正常扫描点开时由 `Store.enrich()` 补正文、修正旧标题；未被重新点开的旧行
  暂时没有正文（RSS 仍保留原链接/时间）。
- 测试：`tests/test_content.py` 7 个用例（标题清洗、旧库迁移、正文写入、RSS CDATA、旧标题回填正文）；
  原分组用例 9 个继续通过。


## 单 APK（root，不需要 Termux）

仓库新增 `apk/`：一个 root-only APK 包装，内置 Python 运行时、现有 `mobile/`/`werss/` 代码和 OCR 模型。
首次启动解压到 APK 私有目录，以 root 运行 `python -m mobile.web`，APK 原生界面通过本机 API 管理；不再需要安装/打开 Termux。

当前体积约 106MB；已去掉 scipy/pip，并改用纯 numpy 连通域。要再明显缩小必须原生重写 OCR/导航/UI（目标约 40MB）。

- 安装：`adb install -r apk/build/werss.apk`（或 `dist/werss-0.8.0.apk`）
- 首次启动在 Magisk/KernelSU 给 `werss` root 权限，等待解压（约 327MB）
- 默认端口 18765；若检测到 Termux 的旧 `werss.db`，首次会复制一份（不覆盖 APK 自己的库）
- 原生界面为微信风格单行列表：右上角 ⋯ 菜单管理添加/设置/日志/重启；账号右侧是抓取/测试/记录/删除
- 每个公众号可以设置多个每日抓取时间；点击账号行可编辑名称和时间
- 前台服务常驻一条低优先级状态通知（W 图标），用于保活和健康监督
- Java supervisor 每 10 秒检查 `/api/health`，Python 退出或连续无响应会自动重启并通知
- 原生「设置 → 调度」可修改 `jitter_min`、`retry_minutes`、`gap_min`、`gap_max`
- 抓取失败、微信调试通道失效、Python 崩溃时另发高优先级通知；通知里点开直接回到 App
- 原生界面增加「发布到网站」：填 Worker 的 `publish_url` 和 token；只走 Cloudflare，不再有 git
- 原生界面增加「抓取设置」：`fetch_full_text` 开关，关闭后新文章不存正文且 RSS 不输出 `content:encoded`
- 网站部署见 `site/README.md`（一个 Cloudflare Worker + KV，公开读、token 写）
- 构建说明和限制见 `apk/README.md`；构建脚本 `scripts/build_apk.sh`
- 仍是 root + 微信 8.0.63 + 当前屏幕坐标；没有原生重写 OCR/导航，内部复用 Python 引擎
- **不要和 Termux 版同时运行**；切换前先停 Termux 服务。APK 首次会复制旧库，之后两套数据各自独立
