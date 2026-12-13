> **仓库整理说明（2026-12）**：当前主线是 `apk/`。文中出现的 `mobile/`、`werss/`、`tests/`、`scripts/` 路径属于历史布局，源码已归档到 `backup/phone/`、`backup/server/`、`backup/tests/`，仅作参考。

# 微信公众号 RSS 采集系统 —— 项目全记录

> 目的：把整个项目从背景到代码完整记录下来，方便后续接手的人（或其他模型）快速建立上下文。
> 代码位置：/home/ghost/werss_fetch（Python 3.11 + venv）
>
> **只想看现状**：直接跳到 [第 14 节 当前进度快照](#14-当前进度快照2026-10-26-深夜)（内含 2026-11-29 数据刷新）
> （两套代码分工、功能清单、数据现状、修过的问题、运维速查、已知限制）。
>
> **想自己从头实现一遍**：看 [IMPLEMENTATION.md](IMPLEMENTATION.md)——面向会 Python 基本语法的开发者，
> 按十层结构讲设备/OCR/导航/解析/CDP/水位线/拟人化/调度，含里程碑和排障手册。
>
> **审查与风险清单**：见 [REVIEW.md](REVIEW.md)——P0/P1/P2 问题、复现证据、修复顺序和文档不一致清单。

---

## 1. 背景与目标

微信公众号不提供 RSS。常见替代方案（RSSHub 公共实例、wewe-rss、wechat2rss）要么依赖非官方接口易失效，
要么只能覆盖被收录的号，加不了任意公众号。

本项目的思路：**用一台真实手机，像人一样打开微信、点进公众号、读文章，把标题/发布时间/链接取出来，生成 RSS**。

约束条件（用户明确提出）：

- 不接受 root 微信、不 hook、不抓包、不改微信
- 纯模拟人手操作，尽量避免被风控
- 只要标题、发布时间、链接，不需要全文
- 十几个公众号，每个号可以设定各自的抓取时间
- 每个号一个 rss.xml，增量更新

---

## 2. 运行环境

| 角色 | 配置 |
|---|---|
| 手机 | MI 6X (wayne) / Android 10 / MoKee / **已 root** / 无锁屏 / 微信 8.0.63（固定版本不升级） / 1080x2160 @480dpi |
| 手机地址 | 192.168.2.189:5555（adb over WiFi，persist.adb.tcp.port 持久化） |
| 服务器 | Debian 12 / Intel Celeron N2940（4 核，**无 AVX/AVX2**）/ 3.9GB 内存 / 192.168.2.210 |
| 依赖 | rapidocr-onnxruntime 1.4.4、onnxruntime 1.31、numpy、pillow、scipy、pyyaml、pypinyin |

---

## 3. 技术路线探索：什么行，什么不行

### 3.1 控件识别：四次尝试，只有两条路活下来

**尝试一：uiautomator / 无障碍（不可行）**

微信主动屏蔽了无障碍树。三种页面 dump 出来都只有 1 个 0x0 节点：

```
<node index="0" text="" class="" package="com.tencent.mm" bounds="[0,0][0,0]" />
```

微信首页、公众号主页（ContactInfoUI）、文章页都试过，全是空。原因是微信设置了
importantForAccessibility 之类的屏蔽，加上新版页面大量使用 Flutter（BizFlutterTLFlutterViewActivity）。
**结论：整条路放弃，不要再尝试 uiautomator dump。**

**尝试二：Appium + 切 WebView context（未采用）**

有资料显示可以切到 WEBVIEW_com.tencent.mm 上下文读 DOM 和 current_url。理论可行，
但 Appium 极重（要起 server、装 driver、chromedriver 版本必须和内核匹配），而且只能覆盖 H5 页面，
原生页面依然抓瞎。最终用更轻的 CDP 直连替代。

**尝试三：Chrome DevTools Protocol（可行，且是核心）**

微信内置浏览器是 XWeb（腾讯自研 Chromium），在微信里打开一次
debugxweb.qq.com/?inspector=true 之后，设备上会出现抽象 unix socket：

```
@webview_devtools_remote_<pid>
```

adb forward 到本地后即可用标准 CDP：

```
GET  /json/version   -> Android-Package: com.tencent.mm, Browser: Chrome/142, Protocol 1.3
GET  /json           -> 列出所有可调试页面（url/title/ws 地址）
WS   Runtime.evaluate -> 在页面里执行 JS
```

实测拿到文章页后：

```
location.href                       -> https://mp.weixin.qq.com/s?__biz=...&mid=...&idx=...&sn=...
document.querySelector(#activity-name).innerText  -> 文章标题
document.querySelector(#publish_time).innerText   -> 2026年10月23日 16:00
document.querySelector(#js_name).innerText        -> 公众号名
typeof ct                                         -> 精确发布时间戳（部分模板有）
```

**重要发现：inspector 开关写在微信配置里，跨微信重启保留**（force-stop 后重启仍有效），
所以只需人工开一次。

**尝试四：截图 + OCR（可行，是导航的唯一手段）**

微信的公众号主页是原生 + Flutter，没有任何 DOM，只能靠截图识别。
OCR 用的是 PP-OCRv4（检测 + 方向分类 + 识别），后来自己写了 numpy 版（见 3.4）。

### 3.2 取文章链接的三种方式

| 方式 | 做法 | 结论 |
|---|---|---|
| CDP | 点开文章，/json 里直接读出完整 URL | **采用**，零剪贴板操作 |
| 剪贴板 | 微信 ... → 复制链接 → Clipper 广播读取 | 备用。Android 10 需要 appops 授权，且每篇多 3~4 次点击 |
| 长按菜单 | 列表长按复制链接 | 微信列表页没有这个入口，不可行 |

### 3.3 明确被证伪的做法（不要重复）

| 做法 | 结果 |
|---|---|
| am start 打开 WebViewUI 传 url 参数 | Activity 能起来但**页面全白**，-d 参数、webview_type 参数都试过 |
| 用 VIEW intent 让微信打开 http 链接 | 微信不注册该 intent，No activity found |
| 从公众号列表点进去就是主页 | 进的是**会话页** ChattingUI，还得点右上角才是主页 |
| 主页第一屏直接解析 | 列表异步渲染，经常空白；且顶部被「作者精选」占掉大半 |
| 用 clip 方式在 Android 10 读剪贴板 | 系统限制前台应用才能读，需要 appops 或 root |

### 3.4 手机上能不能跑（Termux 验证）

实测结论：

- Termux 里 python + python-onnxruntime 可用（还有 NNAPI/XNNPACK 后端）
- **cv2 装不上**（Termux 无 python-opencv，PyPI 的 aarch64 wheel 是 glibc 的），RapidOCR 无法直接运行
- 自己用 numpy + scipy 重写了一个精简版 OCR（ocr_lite.py），手机可跑

速度对比（同一张 1080x2160 截图，28 个文本块）：

| 环境 | 实现 | 耗时 |
|---|---|---|
| 服务器 N2940 | RapidOCR | 19.1s |
| 服务器 N2940 | LiteOCR | 10.1s |
| 手机 骁龙660 | LiteOCR | **4.9s** |

单模型拆解（服务器 / 手机）：检测 5.35s / 1.10s，识别单框 0.35s / 0.123s。
瓶颈是识别（框数 × 单框耗时），不是检测——实测把检测分辨率从 736 降到 640 几乎没有收益。

准确率：LiteOCR 与 RapidOCR 在同一张微信截图上 26/29 一致，差的三个是状态栏网速和两个话题标签。

---

## 4. 最终架构

```
调度层   scheduler.py   tick 模式，systemd timer 每 10 分钟唤醒
设备层   adb.py         连接/截图/点击/滑动，自动重连
视觉层   vision.py      截图、OCR、点击、滚动、整屏指纹
识别层   ocr.py/ocr_lite.py  两种后端可切换
导航层   discover.py    通讯录 -> 公众号 -> 列表找号 -> 会话页 -> 右上角 -> 主页
取数层   article.py     点开文章 -> CDP 取数 -> 拟人化阅读 -> 返回
解析层   profiles.py    主页 OCR -> 文章卡片（含坐标）
存储层   store.py       SQLite：accounts / articles
输出层   rss.py         每号一个 rss.xml，全量重建 + 原子替换
```

数据流：

```
定时触发 (scheduler.tick)
  -> 导航到公众号主页 (discover)
  -> 截图 OCR 切出卡片 (vision + profiles)
  -> 逐张点开 (vision.tap)
  -> CDP 读标题/时间/链接 (article.extract)
  -> 与水位线比较，新文章入库 (store)
  -> 拟人化阅读（滚动 + 停留）
  -> 返回主页，校验列表位置
  -> 重建 rss.xml (rss)
```

---

## 5. 关键设计决策

### 5.1 水位线必须用 (mid, idx)

一次群发可以有多篇图文，**mid 相同、idx 不同**。只用 mid 判断会把同一次推送的第二篇当成旧文。
所以每号记录 (max_mid, max_idx)，比较时按元组字典序。

### 5.2 guid 必须带 slug

曾经的 bug：guid 用 biz:mid:idx，导航失败读到别的号的文章时，INSERT OR IGNORE 会静默丢弃，
日志只显示「库内 0 篇」。现在 guid = slug:biz:mid:idx。

### 5.3 进主页后要校验账号名

导航失败时页面还停在上一个号，而「当前 Activity 是 ContactInfoUI」这个判断会直接通过。
现在进主页后 OCR 标题栏，名字对不上直接退出（exit 4）并留截图。

### 5.4 卡片解析的三条规则

1. 只扫描「今天/昨天/星期X/N月N日」这类日期头**之下**的卡片——上面的「作者精选」是合集，要跳过
2. 卡片标题后面必须跟「阅读N赞M」，否则丢弃（封面图里的水印文字会被 OCR 认出来，不满足这条）
3. 折行合并靠纵向间距 + 横向重叠，不靠左边界对齐（标题可能居中）

### 5.5 从文章返回后要校验列表位置

微信会记住主页滚动位置，返回时可能偏移一行。按旧坐标点会点到隔壁卡片。
做法：整帧摘要（去掉状态栏和底部导航后，对像素做 blake2b），只会在画面**完全没变**时相等；
变了就重新 OCR 本屏。2026-11-29 从 24x32 二值指纹改成逐像素摘要，避免“中间位置”和“到顶/到底”
被误判成同一屏而少扫文章。latest 命令干脆每篇都重新识别一次。

2026-12-04 实测发现：`back_to_profile` 只等 `ContactInfoUI`，返回动画没结束时截图会拍到
「左边列表、右边文章」的转场帧；此时 hash 必然不同，下一轮重新 OCR，锚点也容易丢。
现在 `back_to_profile` 在 activity 到达后继续等两帧屏幕摘要一致（至少 0.8s）再返回；
转场帧不会再进入 OCR/锚点判断。

### 5.6 导航不需要滑到顶

公众号列表右侧 A-Z 索引条是**固定悬浮**的，任何滚动位置都能点。直接点首字母跳转即可。
字母位置用 OCR 到的 A 和 # 的 y 坐标线性插值算，避开 OCR 把 H 认成「工」、O 认成「0」的问题。

### 5.7 拟人化模型

**手势**（每次现场采样，不是固定区间）：

- 距离用混合分布：60% 小幅(0.10~0.28 屏)、28% 中幅(0.28~0.50)、12% 大步(0.50~0.78)
- 拖动时长 = 距离 / 瞬时速度，速度取对数正态（列表中位 950px/s，正文 1500px/s），列表 6% 概率 ×1.8~3.2、正文 12% 概率 ×1.6~2.6（甩一下）
- 列表停顿：中位 1.6s，12% 概率 3~8s，10% 概率几乎不停

**阅读深度**：50% 读到底、30% 读 45~85%、20% 只扫开头。旧文一律 8~28%。
读完到文末会用 scrollY 校正，最多补 3 下；到尾部只停 0.6~1.4s 就退出。

**注意单位换算**：页面里的 scrollHeight / innerHeight 是 CSS 像素，adb 滑动是物理像素，
这台机 devicePixelRatio = 3。不换算会导致「计划滚 9 屏实际只走了 3 屏」（曾导致读 120 秒只到 55%）。

**调度**：计划时间 ±jitter_min（默认 90 分钟）抖动，抖动量由 md5(slug + 日期 + 时段) 决定（同一天多次 tick 结果稳定）；
不按天跳过；错过计划超过 6 小时顺延到明天；单次抓不完且**有新增**（hit_limit 且 new>0）
时 20~50 分钟后补跑；**0 新增又没扫完**不补跑，按失败退避（30 分钟，连续 3 次顺延到明天）。

---

## 6. 踩过的坑（按发现顺序）

| # | 现象 | 根因 | 修法 |
|---|---|---|---|
| 1 | uiautomator dump 只有 1 个 0x0 节点 | 微信屏蔽无障碍树 | 放弃 UI 树，改 OCR |
| 2 | uiautomator dump /dev/tty 拿不到 XML | Android 10 不回显 | 回退到 /sdcard 再 cat |
| 3 | dumpsys window windows 无输出 | Android 10 改了参数 | 改用 dumpsys window |
| 4 | 导航失败时读到上一个号的文章且不报错 | Activity 判断通过 + guid 撞车 | 校验账号名 + guid 带 slug |
| 5 | 一次推送的第二篇被判为旧文 | 水位线只用 mid | 改成 (mid, idx) |
| 6 | 丁香医生首屏解析不到卡片 | 列表异步渲染，滑到顶立刻截图是空白 | 服务器版：空屏不消耗预算、最多试 3 次且等 2s；手机端：连 2 轮空屏翻大半屏，翻后指纹不变才按到底处理 |
| 7 | 标题为空、时间为空 | 不同账号模板 selectors 不同；时间是「3小时前」「10月22日」 | 多选择器兜底 + ct 时间戳 + 相对时间解析 + OCR 标题兜底 |
| 8 | 同一篇被连续打开 4 次 | 大图卡片整块是热区 | 服务器版：连续 2 次重复 mid 就换屏；手机端：`seen_key` (mid,idx) + `tried_titles` + 标题包含关系去重 |
| 9 | 读文章永远到不了文末 | CSS 像素 vs 物理像素 | 乘 devicePixelRatio 换算 |
| 10 | 文章读完还在尾部杵着 | 收尾 sleep 太长 | 0.6~1.4s，并压缩单步上限 |
| 11 | 返回后点错卡片 | 列表位置偏移 | 整屏指纹校验 / 每篇重新识别 |
| 12 | lite OCR 输出像字但全错 | 模型 metadata 的字表没有 blank，class k 对应 chars[k-1] | 补空串 + 末尾空格类 |
| 13 | WiFi 掉线导致整轮任务中断 | 省电模式 + 链路质量 | adb 自动重连重试 + 关 WiFi 省电 |
| 14 | 重连后所有卡片「点了没反应」 | 微信新起 xweb 进程，旧 forward 失效 | 等待超时后重新扫描 socket 并 forward |

---

## 7. 数据模型与输出

```
-- accounts: slug, name, max_mid, max_idx, next_due, last_result, last_run
-- articles: guid(PK), slug, title, url, publish_ts, publish_text, author, mid, idx, biz, created_at
```

RSS 2.0，每号 feed/<slug>/rss.xml，全量重建后 os.replace 原子替换。
链接会先 clean_url() 去掉 sessionid/pass_ticket/exportkey 等会话参数，只保留 __biz/mid/idx/sn/chksm。

---

## 8. 怎么运行

```
python -m werss.probe --host 192.168.2.189 info     # 设备信息
python -m werss.run whoami                          # 当前界面 + CDP 页面
python -m werss.run account 果壳 --slug guoke --open   # 抓一个号（增量）
python -m werss.run latest 果壳 --count 5 --open       # 临时查最近 N 篇
python -m werss.run all                              # 按配置跑全部
python -m werss.scheduler tick                       # 执行到期的号
python -m werss.scheduler status
./scripts/install_systemd.sh                         # 装成 systemd timer
```

---

## 9. 检测风险分析（结论）

风险从高到低：**协议/hook/多开 >> 行为节奏 > adb 注入指纹 >> 截图 ≈ 0**

- **截图**：adb exec-out screencap 由 shell 经 Binder 调 SurfaceFlinger，不经 SystemUI，无通知无回调，
  应用层不可见。FLAG_SECURE 只防不报。Android 14 才有 DETECT_SCREEN_CAPTURE，且针对 SystemUI 截屏。
  唯一痕迹是 100ms 的 screencap 进程，微信不做 /proc 扫描。
- **adb input**：有指纹（deviceId=0、压感恒定、无历史采样点），但微信没有公开证据查这个。
  有 root 的话可以升级成 sendevent 直打 /dev/input，指纹消失（未做）。
- **CDP**：inspector 是微信官方调试开关，attach 不改包不 hook，只在页面 JS 上下文执行。
- **真正要防的是行为**：固定时间、1 秒读完、24 小时在线。所以做了较大抖动、阅读深度。

---

## 10. 已知限制

- 公众号主页是原生的，**必须点开每篇文章才能拿到链接**，无法一次性读全列表
- 发布时间偶有缺失（页面只给「10月22日」且没有 ct），会落到当天 00:00
- 卡片标题可能带「全文」等噪音（lite OCR），只影响去重，不影响最终数据
- 单号约 2~3 分钟，瓶颈已经从 OCR 转移到「每篇 40~90 秒的阅读停留」
- 手机 WiFi 质量不稳（曾 40% 丢包），已加自动重连，但物理链路仍是隐患

---

## 11. 代码索引

| 文件 | 职责 |
|---|---|
| werss/adb.py | 设备层，subprocess 调 adb，自动重连 |
| werss/cdp.py | 抽象 socket 发现、forward、/json、极简 WebSocket 客户端 |
| werss/vision.py | 截图、OCR 调用、点击、滚动、整屏指纹 |
| werss/ocr.py | RapidOCR 封装 + lite 后端切换 |
| werss/ocr_lite.py | 纯 numpy/scipy 的精简 OCR |
| werss/profiles.py | 主页 OCR -> 卡片解析 |
| werss/article.py | 文章页取数 + 拟人化阅读 |
| werss/discover.py | 通讯录 -> 公众号 -> 主页 导航 |
| werss/store.py | SQLite 存储 + 水位线 |
| werss/rss.py | RSS 2.0 生成 |
| werss/run.py | CLI：whoami/cards/account/latest/all |
| werss/scheduler.py | tick 调度 |
| werss/probe.py | P0 诊断工具 |

---

## 12. 下一步：迁移到手机

目标：不依赖服务器和 WiFi，全部在手机上运行，并提供配置/测试界面。

关键简化：**手机上不需要 adb**

| 能力 | 服务器做法 | 手机做法 |
|---|---|---|
| 截图 | adb exec-out screencap | su -c screencap -p（读 stdout） |
| 点击 | adb shell input | su -c input tap |
| CDP | adb forward + localhost | 直连抽象 socket |

形态：Termux 里跑 Python 服务（绑定 0.0.0.0:8765，浏览器访问 127.0.0.1:8765），浏览器打开即可配置和测试，
可添加到主屏幕当 App 用；APK 版本已改为原生 Android 界面。

服务器端代码（本仓库）保持不动，两套并存。

### 代码怎么上手机

手机上的运行目录是 `/data/data/com.termux/files/home/werss_app/`：

```
werss_app/
  mobile/      # device.py vision_local.py cdp_local.py engine.py web.py cli.py ui.html
  werss/       # 从服务器端原样复制的包（discover/article/store/rss/ocr_lite…）
  feed/        # 生成的 rss
  models/      # onnx 模型
  config.json  # 公众号与时间
  werss.db
```

改完本地代码后：

```bash
scripts/deploy_mobile.sh                 # 默认 192.168.2.189:5555
```

脚本做五件事：`adb connect` + 建目录 → push `mobile/` 与 `werss/` 的 .py/.html →
chown 给 Termux uid(10173) → 清 `__pycache__` → 调 `/data/adb/service.d/00-werss.sh` 重启服务并探活 `/api/state`。


## 13. 手机端进展（2026-10-25）

目标：全程在手机上跑，不依赖服务器和 WiFi。代码在 mobile/ 目录，服务端 werss/ 未改动。

### 已经跑通的能力（真机验证）

| 能力 | 实现 | 实测 |
|---|---|---|
| root shell | subprocess su -c | wm size / input / dumpsys 都正常 |
| 截图 | su -c screencap -p 读 stdout，PIL 解码 | 0.55s / 张 |
| OCR | ocr_lite（numpy + scipy + onnxruntime） | 4.9s / 1080x2160 |
| CDP | 直连抽象 socket，不用 adb | /json 与 Runtime.evaluate 均可用 |
| 导航 | 复用 werss.discover | 通讯录 -> 公众号 -> 主页 打通 |
| 取数 | 点开文章 -> CDP 提取 | 成功拿到标题/时间/链接 |

### 关键前置条件

1. **必须用 root 跑 Python**（su -c python ...）。普通 Termux 用户连不上微信的抽象 socket，
   SELinux 会直接 EACCES。
2. Magisk 里要给 Termux 授权（policy=2），可以用 magisk --sqlite 直接写数据库，免去弹窗点击。
3. pypinyin 必须装——公众号列表的 A-Z 索引跳转依赖它，缺了就只能退回滚动查找。

### 踩到的坑

| 现象 | 根因 | 修法 |
|---|---|---|
| su 报 Permission denied | Magisk 没给 Termux 授权 | magisk --sqlite 把 policy 改成 2 |
| 抽象 socket EACCES | SELinux 限制 untrusted_app 连接别的应用的 socket | 整个 Python 用 su 跑 |
| initial 为空、导航找不到号 | 手机没装 pypinyin | pip install pypinyin |
| 卡片点了 `[open] False` | pages() 逐个 socket 发 HTTP，无关 socket 卡 6s 超时，12s 窗口只够一轮 | 超时压到 1.2s，等待放宽到 20s，并加 location.href 兜底 |
| 重启后 adb 5555 拒绝连接 | 之前用的是 `adb tcpip 5555`，只写临时的 `service.adb.tcp.port` | `setprop persist.adb.tcp.port 5555` |
| 重启后服务没起来 | Termux:Boot 脚本里的 su 在开机早期不返回，脚本被回收 | 改用 Magisk `/data/adb/service.d` 以 root 直启 |
| 点「立刻抓取」进了一个群聊然后卡住 | 底部 tab 栏实际在 0.917h，硬编码的 0.96h 落在导航栏上 → 没切到通讯录 → 紧接着按「公众号」的坐标点下去，正好点在聊天列表的群聊上 | 底部 tab 改用 OCR 找「通讯录」再点（找不到才退回 0.917h）；切完先校验标题栏是「通讯录」，不是就退一次重来；点开列表后如果不是公众号主页而是群资料页，退两层回列表 |
| 失败被当成成功（日志写「完成：新增 0 篇」） | run_account 失败时返回 {"error": ...}，web 层只读 res["new"] | 有 error 就抛异常，任务记失败并写日志；latest() 也改成抛错 |
| 聊天页/首页 activity 都是 LauncherUI | 微信 8.0.6x 的所有 tab 和聊天页都在 LauncherUI 里，只有会话页 (ChattingUI) 和主页 (ContactInfoUI) 才独立 | ensure_home 增加底部 tab 栏 OCR 校验，别只信 activity |
| 一次群发的第 2、3 篇永远抓不到 | 页内去重只比 mid，但一次群发共用一个 mid、只有 idx 不同 | 去重键改成 (mid, idx)，和水位线一致 |
| 抓到昨天的文章后还继续打开前天的 | 停止条件是"连续 3 篇已收录"，而且已收录的也要跑一遍拟人阅读 | 改成水位线边界：mid 比水位线小就立即停止；同一次群发（mid 相同）继续看兄弟篇；已收录的不再整篇阅读，直接返回（2026-12-02 改为翻 1~2 下再返回，避免秒退） |
| 一次群发超过 3 篇时，后面几篇永远抓不到 | 列表只显示前 3 篇 + 「余下 N 篇」，不点开就看不到其余；而且展开后是紧凑行，标题经常只 OCR 出一两个字，被"标题至少 6 字"的过滤条件丢掉 | 每轮先找「余下 N 篇」并点开；卡片长度下限降到 1、x 上限放宽到 0.98w（紧凑行标题在右侧）；实测补齐了差评一次群发里漏掉的两篇 |
| 首抓把历史全抓了 | 水位线为 (0,0) 时 `mid < wmid` 永不成立，抓满 max_n 就补跑，一路往几个月前回溯 | 首抓只认当天，且期间不推进水位线，走完一整天再落 |
| 首抓抓到一半被 max_n 截断，剩下的永远抓不到 | 每篇都推进水位线，截断后剩余文章 mid 更小，下次被当成"已过边界" | 首抓期间水位线先攒着，hit_limit 时保持为空，下一轮继续从当天开始 |
| 公众号头像（名字第一个字）被当成文章卡片 | 头像文字后面恰好跟着阅读数行，解析器把它当成卡片 | 1~2 个字的卡片要求 x 在右半边（紧凑行在右侧，头像在左侧） |
| 点开文章后要等 20 秒才拿到页面 | 用 devtools target id 判断"新页面"，微信复用了同一个 id，只能等到超时 | 改成比较 URL：换过地址才算新文章 |
| 每轮都要把已入库的文章挨个点开再立刻退出 | 列表页只能读到标题，之前只靠 mid 判断新旧，不点开就不知道 mid | 列表页先按标题比对库内文章，命中就不点开；mid/idx 从库里反查，跳过也能推进水位线 |
| 按标题跳过会把新文章误判成旧文 | 列表标题常被折行截断，只认出后半截；系列名（如"这是今天的其他大新闻！"）也可能雷同 | 只做「归一化全等 ≥6 字」和「库内标题以它开头 ≥14 字」，不做任意包含匹配；认不出的照旧点开（漏抓的代价远大于多点一次） |
| publish_text 取到的是作者名（如「张应超」） | .rich_media_meta_text 一个 class 同时用在作者和时间上，取第一个就可能是作者 | JS 里先按日期样式过滤 meta 文本再取；Python 侧再兜一层 DATE_RE，不像日期的直接丢弃（时间戳仍以 ct 为准） |
| 同一张卡片被连点三次 | 去重键是「屏幕指纹 + 标题 + 坐标」，而屏幕指纹每轮都在变；标题 OCR 还会在「屁/尼」这类形近字上抖动 | 改成按标题集合去重（tried_titles + 包含关系），指纹只用来判断列表是否到底 |
| 抓到的文章没有发布时间（RSS 里缺 pubDate） | 只等 URL 变化就取数：标题走 og:title 先出现，`ct` 和 `#publish_time` 要等正文渲染，于是 mid/标题都有、时间空着，`valid()` 又没查时间 | `valid()` 增加时间校验（`publish_ts` 或 `publish_text` 必须有一个），取数改成每 0.7~1 秒轮询、最多 6 秒；标题是「微信公众平台」说明还是壳页，同样判失败 |
| 某个号每 40 分钟就重抓一次、永远"未扫描完" | 水位线落后于库里内容 → 每轮必须重扫已入库的文章；而"库里已有"会把边界计数清零，凑不够停止条件；预算耗尽后又排补跑 —— 三者形成死循环（丁香医生一天跑了 19 次） | 库里已有计入"已看过"计数（连续 6 篇判定完成）；预算耗尽且 new==0 且点开 ≥6 篇直接判完成，并把水位线补到本轮最大值 |
| 每号一次只多出 1 篇、却报 hit_limit | 循环预算 max_n+2 轮，实际每篇要两轮（一轮点开、一轮因为卡片点过而下滑） | 预算改成 max_n*3+4 |

> **2026-12-01 更新**：上表是历史踩坑记录。当前手机端按 `mid` 分组，所有候选点开确认，
> 不再按标题/日期/连续篇数判断；详见 14.3 与 14.5.6。

### 已完成

- Web UI：配置公众号、设时间、测试抓取、看日志（127.0.0.1:8765）
- 定时：进程内循环 + 开机自启（Magisk service.d）
- 输出：feed 目录 + 简单 HTTP 服务，供阅读器订阅

### 抓取判定规则（2026-12-13 起：按发布时间分组 + prefix_ts/floor_ts）

手机端 `mobile/engine.py` 按发布时间从新到旧推进，不再用 `mid` 大小判断新旧。
`accounts` 表保留 `prefix_mid/init_floor_mid` 作为组身份和展示，并新增
`prefix_ts/init_floor_ts`（完整边界的发布时间，Unix 秒）。旧 `max_mid/max_idx` 只作为展示水位。

**为什么不能用 mid：** 微信的 `mid` 不保证随发布时间递增。定时/草稿发布的文章可能
“发布时间更新、mid 更小”，如果用 `cur_mid < prefix_mid` 提前停止，会把新文章误判成旧文章。
真实案例：`中国国家地理` 的 `勿忘国耻，圆梦中华`（mid=2653189057，发布 2026-12-13 09:00）
排在 prefix 组 mid=2653189065（发布 2026-12-12 09:00）之后，但 mid 更小。

| 场景 | 规则 |
|---|---|
| 分组 | 同一次群发的文章 `mid` 相同、`idx` 不同；列表按**发布时间**从新到旧。扫到 `mid` 变化即上一组结束 |
| 首次初始化 | `init_floor_mid=0`：从最新一组开始，**完整走完 3 次更新**后初始化：`prefix_mid=第1组mid`、`prefix_ts=第1组publish_ts`、`init_floor_mid=第3组mid`、`init_floor_ts=第3组publish_ts`；第4组的第一张卡只作为边界打开确认，不保存 |
| 首次不足 3 组 | 列表到底且最后一组完整：`prefix_ts=第1组publish_ts`、`init_floor_ts=最旧组publish_ts` |
| 日常扫描 | 从顶部开始，所有候选卡片都点开确认 `mid/idx`；不用日期、标题、旧水位线跳过 |
| 组完整 | 组内每张出现的卡片都成功取到数据（或确认库内已有），没有页面/取数/身份失败 |
| 组不完整 | 任意一张没确认 → 本轮 `completed=False`，`prefix_ts/init_floor_ts` 都不动，下一轮从顶部重扫 |
| 组结算 · 继续 | 组完整且 `cur_ts > prefix_ts`：继续扫下一组（更旧） |
| 组结算 · 停止 | 组完整且 `cur_ts < prefix_ts`（到达上次完整发布时间边界）：停止并推进 `prefix_ts` |
| 组开始 · 提前停止 | 新组 `cur_ts < prefix_ts` 时，该组及更旧内容已在上次完整边界内，直接停止，不再逐篇扫描 |
| 到达初始化 floor | 组完整且 `cur_ts < init_floor_ts`：停止；`prefix_ts` 最多推进到本轮第一组 |
| 列表到底 | 最后一组完整才按完成：初始化时 `floor_ts=最旧组publish_ts`；日常 `prefix_ts=本轮第一组publish_ts` |
| 单轮篇数 | **没有上限**：删除 `max_n`/`max_per_run`；只受 `run_timeout_min`（当前默认 20 分钟）限制 |
| 未完成 | 超时 / 页面没加载 / 取数失败 / 身份未确认 → `completed=False`、`hit_limit=1`，prefix/floor 保持不变 |
| 补扫 | 未完成且 `new>0`：20~50 分钟后补扫，直到抓完 |
| 空转退避 | 未完成且 `new==0`：按 `retry_minutes` 退避；连续 3 次仍无进展则顺延到明天并提示人工检查 |
| 通道熔断 | 连续 3 次点开都拿不到文章页且本轮一张页面都没拿到 → 返回 error（检查 inspector） |
| 水位展示 | 完成一轮后用本轮最大 `(mid, idx)` 更新 `max_mid/max_idx`，仅给 UI/记录看，不参与判定 |
| 正文 | 每篇打开时从 `#js_content` 取 `content_text/content_html`；图片 `data-src` 换成绝对 `src`；RSS 用 `content:encoded` |
| 图文消息标题 | 无 `#activity-name` 且 `og:title` 是整段正文时，标题用「`[图文] ` + 正文首句 ≤60 字」；无正文时用「`[图文] 账号 MM-DD 图文消息」 |
| 不按标题/日期跳过 | 严格模式成为唯一模式；标题只用于候选排序和当前屏屏蔽，不判断新旧 |
| 提取失败 | `valid()` 要求 mid>0、idx≥1、biz/URL 合法、标题非空且不是「微信公众平台」、**有发布时间**、账号与目标号一致（有账号信息时）；0.7~1 秒轮询，最多 6 秒 |
| 页面加载阶段 | 微信先出 `og:title`，再出正文/`#publish_time`/全局 `ct`；URL 变了不能立刻取数 |
| 下滑/到底 | 认不出卡片只小步翻（10~28%）；滚动后逐像素摘要不变视为到底 |
| 公众号改名 | 主页标题栏对不上配置名 → 报错并写出实际标题，失败 3 次顺延明天 |
| 补跑 | 只有未完成才补扫；不按“抓满 N 篇”补扫，完成即排下一天 |

> 这个设计把“抓取是否完成”从启发式计数（连续几篇、当天日期、标题命中）改成了可判定的组状态：
> 只要有一张卡片没确认，组就不完整，prefix 不前进；不会因为旧文章多、置顶旧文或标题抖动而漏新文。

### 待完成

- 手机 IP 固定（DHCP 租约目前稳定在 192.168.2.189，但换路由/清租约会变）

### 手机端 Web UI（已完成）

访问：手机浏览器打开 http://127.0.0.1:8765 ，可「添加到主屏幕」当 App 用。

| 功能 | 说明 |
|---|---|
| 公众号列表 | 名称 / 计划时间 / 下次执行 / 已存篇数 / RSS 链接 |
| 增删改 | 名称 + slug + 时间；新增时自动排到下一个计划时间，不会立刻触发 |
| 测试抓取 | 输入公众号名和篇数，现场抓回来显示标题/时间/链接 |
| 立刻抓取 | 走完整流程：抓取 -> 入库 -> 重建 rss |
| 日志 | 最近 200 行，5 秒刷新 |
| 已入库文章 | 每张卡片上的「记录」展开该号已入库的文章：标题（可点开原文）、发布时间；数据来自 `/api/articles?slug=&limit=`，只允许本机访问 |
| 抓取记录 | 每次抓取一条，按时间倒序：时间 · 公众号 · 结果。点开看这一次的详细日志（导航、每篇的 mid.idx、新增/已收录、阅读时长）。落在 `runs.jsonl`，重启不丢；`/api/runs` 列表、`/api/runs?id=` 详情 |
| 状态提示 | 顶部实时显示「正在抓取 X · 1 分 35 秒（请勿操作手机）」，空闲时显示上次结果；刚跑完弹绿色提示条 8 秒。同时手机上振两下（失败长振一下）作为不看屏幕时的提示 |
| RSS | /feed/<slug>.xml，局域网可访问；其它 API 只允许本机 |

调度器跑在同一个进程里，60 秒轮询一次，抖动/跳过/补跑逻辑和服务器版一致（错过超过 6 小时顺延到明天）。

### 开机自启（已验证：冷启动后 30 秒内服务可用）

手机已 root（Magisk 26.3），最稳的做法**不是** Termux:Boot，而是 Magisk 的 service.d：

```
/data/adb/service.d/00-werss.sh   # root 身份，等 sys.boot_completed 后再等 12s 启动
```

脚本要点：

- 轮询 `getprop sys.boot_completed`，最多等 5 分钟，避免开机早期 WiFi/存储未就绪
- 自己导出 Termux 的环境再 exec python（root 直接跑，不需要 su）：
  `HOME`、`PREFIX=/data/data/com.termux/files/usr`、`PATH`、`LD_LIBRARY_PATH=$PREFIX/lib`、`TMPDIR`
- 启动前 `pkill -f mobile.web`，反复触发也只有一个实例
- 输出 `>> ~/web.log`（超过 2MB 轮转）

**为什么放弃 Termux:Boot**：Termux:Boot 0.8.1（F-Droid 签名，与 Termux 共用 uid 10173）确实收到了
BOOT_COMPLETED 并执行了 `~/.termux/boot/00-werss.sh`（logcat：`Executed files at boot: 00-werss.sh`），
但脚本里第一处 `su -c ...` 在开机早期不返回，脚本卡住、进程 34 秒后被系统回收，服务始终没起来。
同一脚本用 `am broadcast -a android.intent.action.BOOT_COMPLETED -p com.termux.boot` 手动触发却完全正常
（因为那时系统已经起来、su 可用）。所以 `~/.termux/boot/00-werss.sh` 现在只作兜底：
先 `pgrep -f mobile.web`，已经在跑就直接退出，避免顶掉 service.d 起的实例。

另外 `adb tcpip 5555` 是临时的（只写 `service.adb.tcp.port`），重启就没了。
要重启后仍能 `adb connect`，得 `su -c "setprop persist.adb.tcp.port 5555"`（已验证：重启后直接
`adb connect 192.168.2.189:5555` 即 device）。

实测（2026-10-25 22:55 冷启动，拔掉 adb 手动干预）：boot_completed 后约 30 秒 `python -m mobile.web`
以 root 起来，`/api/state` 200，账号配置与水位线完整保留，局域网 `/feed/guoke.xml` 200。

实测：

- POST /api/test 拿到《有的人不做任何医美…》，耗时约 1 分钟
- POST /api/run 入库并生成 /feed/guoke.xml，水位线更新到 2652380400.1
- curl /feed/guoke.xml 返回标准 RSS

这一轮修掉的 bug：

| 现象 | 根因 |
|---|---|
| 任务失败 KeyError slug | engine 入库前没给 data 补 slug 字段 |
| 新增公众号立刻触发抓取 | 添加时没有排期，next_due 为空即视为到期 |
| /feed/guoke.xml 返回 bad | 路由的正则不接受 .xml 后缀 |
| 启动报 No time zone | 手机没有 tzdata |
| 启动报缺少 ui.html | 路径指向 HOME 而不是包目录 |
| 重启后 Address already in use | Termux 用户杀不掉 root 进程，要 su pkill |

## 14. 当前进度快照（2026-10-26 建立，2026-12-02 刷新）

### 14.1 一句话

全链路已经在手机上闭环：5 个公众号由手机端 APK（`com.expost.werss`）定时抓，产出每号一个 `rss.xml`，
通过 GitHub Contents API 发布到仓库；服务器版和 Termux 版代码已归档到 `backup/`，仅作参考。

### 14.2 两套代码的分工

| | 服务器版（归档） | 手机 APK（当前主线） |
|---|---|---|
| 代码 | `backup/server/werss/` + `scripts/` | `apk/src/`（Java）+ `backup/phone/mobile/`（Python 引擎） |
| 运行位置 | 服务器 192.168.2.210（Debian，Celeron N2940） | 手机 `/data/data/com.expost.werss/files/app/` |
| 驱动设备 | adb over WiFi（192.168.2.189:5555） | 本机 root shell（`su -c`） |
| OCR | RapidOCR（默认，可切 lite） | 本地 ocr_lite，可切远程 RapidOCR（`www.imatbk.com/ocr`） |
| 调度 | `werss.scheduler` tick + systemd timer | 进程内 60s 循环 |
| 界面 | 无 | 原生 Android（Java）+ 本机 HTTP API（127.0.0.1:18765） |
| 状态 | 归档，仅参考 | 生产使用中 |

两边共享 `werss/discover.py`、`article.py`、`store.py`、`rss.py`、`profiles.py`（归档在
`backup/server/werss/`，APK 构建时打进 `bootstrap.tar.gz`）。导航/取数/存库逻辑只有一份。
**抓取状态机（初始化 3 组 / prefix+floor / 组完整判定）只在 `backup/phone/mobile/engine.py`**，
服务器版 `werss/run.py` 仍是旧的 `known_streak` 逻辑，两边行为不一致，不能直接互换。

### 14.3 功能清单（手机端）

| 能力 | 状态 | 说明 |
|---|---|---|
| 导航到公众号主页 | 完成 | 通讯录 → 公众号 → A-Z 索引跳转 → 会话页 → 右上角主页 |
| 增量抓取 | 完成 | 按 mid 分组；组完整才前进，到达 prefix/floor/到底才停；不按篇数截断 |
| 严格模式 | 完成 | 唯一模式：不按标题/日期/旧水位线跳过，所有候选都点开确认 mid/idx |
| 首次初始化 | 完成 | 只完整抓最近 3 次更新，第 4 组只做边界确认；之后 prefix/floor 推进 |
| 群发多篇 | 完成 | 自动点「余下 N 篇」展开；同 mid 按 idx 去重 |
| 拟人阅读 | 完成 | 新文阅读深度 50/30/20（读完/读一半/扫两眼）；已入库旧文翻 1~2 下（约 10~22% 屏）再返回，不再秒退 |
| 拟人滚动 | 完成 | 列表小步慢滑、正文大步快滑，步长/时长都随机 |
| 定时调度 | 完成 | 每号每天按一个或多个时间排期，±90min 抖动，不跳过当天，错过 >6h 顺延 |
| 补跑 | 完成 | 未完成且有新增：20~50 分钟后继续；不按篇数截断 |
| 失败/空转退避 | 完成 | 任务报错，或未完成且 0 新增 → 按 `retry_minutes` 退避；连续 3 次顺延到明天，UI 标红 |
| 通道异常提醒 | 完成 | 连续点开拿不到文章页时：Web UI 顶部持久红色横幅（`alert.json`，通道恢复后自动消失）+ 三组振动/白灯闪；首次立即提醒、持续失效每 3 小时再提醒一次。Python/ADB 的 `cmd notification post` 不可用，APK 改由 Python 显式广播给 NotificationReceiver 发通知 |
| 原生界面 | 完成 | 增删改号、立即抓取、测试抓取、状态、抓取记录、已入库文章、日志；数据走本机 HTTP API |
| RSS 输出 | 完成 | /feed/<slug>.xml，局域网只读；带 `content:encoded` 全文 |
| 发布 | 完成 | 只走 GitHub Contents API（PAT，不 clone）；失败只写日志 |
| 开机自启/保活 | 完成 | 前台服务 + Java supervisor；Python 退出或健康检查连续失败时自动重启 |
| 构建/安装 | 完成 | `apk/scripts/build_apk.sh` → `apk/build/werss.apk`；`adb install -r` |

### 14.4 数据现状（2026-12-02 01:07 APK 快照，5 个号均已完成初始化）

| 公众号 | 已存 | 水位线 (mid.idx) | prefix/floor | 每天计划 | 下次执行 |
|---|---|---|---|---|---|
| 果壳 | 120 | 2652384370.3 | 2652384370 / 2652384351 | 09:30 | 12-02 10:10 |
| 丁香医生 | 137 | 2658097452.4 | 2658097452 / 2658097281 | 10:20 | 12-02 10:35 |
| 差评X.PIN | 118 | 2654711762.6 | 2654711762 / 2654711169 | 13:10 | 12-03 11:48 |
| L先生说 | 6 | 2247488999.1 | 2247488999 / 2247488996 | 16:40 | 12-02 18:01 |
| 越女事务所 | 22 | 2247516264.1 | 2247516264 / 2247516252 | 21:05 | 12-02 20:48 |

数据来源：手机 `GET /api/state` + `/data/data/com.expost.werss/files/app/werss.db`。
5 个号都已完成首次初始化；12-02 差评补齐了 `mid=2654711762` 的第 6 篇并扫描完成，
库内 118 篇，prefix=2654711762。
仓库里的 `werss.db` / `feed/` 仍是服务器版旧副本，不是手机库。

### 14.5 历史修掉的问题（2026-10 ~ 11，按优先级）

> 下表是分组状态机之前的旧判定/旧修复记录，保留作历史；当前规则见 14.3 与 14.5.6。

| 优先级 | 问题 | 修法 |
|---|---|---|
| P0 | 点了「立即抓取」进群聊卡死 | 底部 tab 改用 OCR 定位（0.96h 的硬编码坐标已失效），切完校验标题栏；`ensure_home` 加底部 tab OCR 兜底 |
| P0 | 失败被当成成功（写「新增 0 篇」） | `run_account` 返回 error 时抛异常，任务记失败并写日志 |
| P0 | 同一次群发第 2、3 篇抓不到 | 去重键 mid → (mid, idx) |
| P0 | 「余下 N 篇」不展开，后面几篇永久丢 | 每轮先找「余下 N 篇」点开；紧凑行标题长度下限降到 1 字、x 放宽到 0.98w |
| P0 | 提取到 mid=0 被当成「已过水位线」 | 校验 mid/标题，重取一次仍失败就跳过，不推进水位线 |
| P0 | 首抓把几个月历史全抓了 | 首抓只收当天；期间不推进水位线，走完一整天再落 |
| P1 | 抓到昨天后还继续打开前天的 | 水位线边界 + 连续 2 篇才停 + 上滑确认「余下」 |
| P1 | 失败无上限每 30 分钟重试 | 连续 3 次顺延明天 + UI 红标 |
| P1 | 公众号名 OCR 变形就找不到 | 名字匹配加归一化（标点/全半角/大小写）与包含匹配 |
| P1 | 点开文章要等 20s 才认到页面 | 用 URL 变化判断新页面，不再比 devtools target id |
| P2 | 单号可能卡死在某一篇 | `run_timeout_min`（当前默认 20 分钟）总时长上限 |
| P2 | 整屏大图导致疯狂小步滑 | 连续 2 轮无卡片就翻大半屏（2026-11-29 起取消大跳：严格模式只小步翻，见 14.5.4） |
| P2 | 改名后一直失败且看不出原因 | 标题栏 OCR 写进日志/错误：「可能改名了」 |
| P2 | 头像被当成文章卡片 | 1~2 字卡片要求 x 在右半边 |

### 14.5.1 2026-10-27 手机端水位线修复

- 手机端水位线改为「本轮开始时的 base」，本轮内不推进；只有真正走到边界（或首抓走完当天）才落库
- 未完成（max_n/超时/返回失败/空屏）统一 `completed=False`，保持旧水位线并触发补跑
- 首抓日期未知不再当作今天；文章校验要求 mid/idx/biz/url/账号都合法
- 加入 `tests/test_watermark.py`：10 个回归用例（多群发不跳号、首抓无当天、首抓中断续抓、水位线落后于库里、标题跳过推进水位线、缺时间的行不跳过、标题前缀边界、`valid()` 全身份与时间校验等）
- 结果：多群发不会再只抓最新一组；中断后下一轮能继续，不会把剩余文章当边界外

### 14.5.2 2026-11-29 抓取空转（通道失效 + 无限补跑）

**现象**：从 11-27 起，5 个号每 20~50 分钟自动跑一轮，`runs.jsonl` 保留的 32 小时有 208 条
（约 150 条/天），每条都是「新增 0 篇 · 未扫描完，稍后补跑」，水位线一直不动。前台页面有文章内容，
但日志里每次点开都写「文章页没加载出来」。

**根因一（环境）：微信 WebView 调试开关被重置**

| 检查 | 结果 |
|---|---|
| `/proc/net/unix \| grep devtools` | 只有 `webview_devtools_remote_26605 -> com.tencent.mm` 和另一个 app 的 socket；**没有 xweb 进程的 socket** |
| `/json/version` | `Chrome/100.0.4896.127`（AOSP WebView），不是开启 inspector 后的 `Chrome/142` |
| `/json/list` | `[]`；前台是 `TmplWebViewMMUI` 文章页时也是空 |
| 微信版本 | `versionName=8.0.63`，`lastUpdateTime=2025-09-14` → 不是升级 |
| 微信数据 | `files/mmkv/` 大量文件 mtime = `2026-11-27 10:03`，正好是最后一篇成功入库的时间 → 数据被重写/迁移，开关丢失 |

结论：`debugxweb` 开关**跨微信进程重启保留，但清数据/数据迁移/恢复后会丢**。
代码不会自动去打开它；本次实测用 ADB intent 尝试可以恢复（见下面的恢复记录），但不保证每次生效。

**根因二（代码）：一次页面失败就撤销完成 + hit_limit 无限重排**

1. `run_account` 里任何一次「文章页没加载出来」都置 `unresolved=True`；收尾时
   `if completed and unresolved: completed=False`。
2. `completed=False` 返回 `hit_limit=1`，但 web 层原来的 `_plan_next` **只看 hit_limit**
   → 20~50 分钟后再排一轮，不管这轮有没有进展。
3. 这些 run 没有抛异常，任务被记「完成」并 `_reset_fail`，失败计数永远清零 → 死循环。

通道恢复前，这个组合能把 5 个号变成 ~100 轮/天的空转。

**修复**

- `mobile/engine.py`：新增通道熔断——连续 3 次点开都拿不到文章页、且本轮一张页面都没拿到，
  直接返回 `error`（提示检查 inspector），不再把 `max_n*4+8` 轮 × 20 秒超时全部耗完。
- `mobile/web.py`：未扫描完时区分收尾——
  - `new>0`：有进展，按原逻辑 20~50 分钟后补跑；
  - `new==0`：无论是通道打不开，还是某张卡片一直确认不了，都按 `retry_minutes`
    退避（默认 30 分钟，连续 3 次顺延到明天，写入 `fails.json`，UI 标红）。
    这样不会因为 OCR 误读「余下 N 篇」或单张卡片异常而无限补跑。
- 「库内 N 篇」改用 `st.count()`，不再显示 `articles(limit=50)` 的截断值。
- 回归测试：`tests/test_watermark.py` 增加「通道全挂 3 次后报错且水位线不动」「能拿到页面时不误触发熔断」，共 12 个用例。
- 通道异常提醒（`mobile/web.py` + `ui.html`）：`run_account` 返回 `page_fails>0 且 pages_ok==0` 时写入
  `alert.json`，Web UI 顶部显示持久红色横幅（含处理步骤），并振动三组 + 白灯闪；
  首次立即提醒，持续失效每 3 小时再提醒一次，任何一次成功打开文章页（含「测试」）后自动清除。
  Python/ADB 的 `cmd notification post` 在这台 ROM 上不可用（NotificationService NPE），但 APK 内的 `NotificationReceiver` 可以直接用 NotificationManager 发通知；因此 Web 横幅保留，APK 额外发系统通知。
  另有 `tests/test_alert.py` 3 个用例；加上性能/视觉/严格模式用例，共 28 个（见 14.5.4）。

**恢复记录（2026-11-29 22:28~22:37，已恢复）**：先用

```bash
am start -n com.tencent.mm/.plugin.webview.ui.tools.WebViewUI \
  --es url "http://debugxweb.qq.com/?inspector=true"
```

尝试（页面当场是白屏，不要据此判断失败）。随后：

- `/proc/net/unix` 出现 `webview_devtools_remote_xweb_26605`（之前没有）
- `/json/version` 从 `Chrome/100` 变为 `Chrome/142.0.7444.173`
- `/json/list` 能列出 `mp.weixin.qq.com` 页面
- `mobile.cli test L先生说 --count 1` 成功取到完整链接
  （`mid=2247488999&idx=1&sn=...`）

**注意**：白屏时无法判断 intent 是否生效，这条恢复路径尚未做复现验证；稳定做法仍然是在微信里
手动打开一次 `http://debugxweb.qq.com/?inspector=true`，再用 `/json/version` 确认。
恢复后失败计数会在下一次成功抓取时清零。

### 14.5.3 2026-11-29 性能优化（实测）

本机（1080×2160 / Termux / lite OCR）实测：全屏 OCR **4.2s**、`screencap -p` **1.17s**、
`screencap` raw **0.30~0.41s**、`su -c true` **52ms**、`dumpsys activity` **74ms**、`wm size` **96ms**。
裁掉顶/底再 OCR 仍是 3.9s（检测固定缩到短边 736，裁图没意义）。

按真实抓取流程改的 6 处：

| 位置 | 改动 | 效果 |
|---|---|---|
| `mobile/device.py` | 手机截图优先 raw（16 字节头 + RGBA），失败退回 PNG | 每屏省 ~0.8s |
| `mobile/vision_local.py` | 整屏 OCR 按逐像素摘要缓存；尺寸缓存 | 打开文章返回/点开失败返回后复用 OCR，省 4.2s/次；摘要只会在画面完全没变时相等 |
| `mobile/engine.py` | 卡片去重改同一屏 `(屏幕摘要, 纵向位置)`，移除“包含/归一化相等” | 相似标题的另一篇不会被误判成已点过；同一篇的重复点开由 `seen_key` 兜底 |
| `mobile/engine.py` | 已收录卡片占满一屏按普通滚动，不再当“空屏”翻大半屏 | 避免一把跳过新文章 |
| `werss/discover.py` | 停在主页时两次 BACK 直接回公众号列表（主页→会话页→列表） | 省掉 首页→通讯录→公众号 一圈 |
| `mobile/cdp_local.py` + `read_article` | socket 列表 1.5s 缓存、`/json` 超时 1.2s、复用 extract 的 chars/scroll | 少起 `su`、少一次 CDP 连接；慢响应不丢页面 |

实测同一组 2 篇（果壳，临时库，`max_n=2`）：**113.0s → 95.0s**，OCR 9→8 次，
打开页面 3→2 次。随后按“稳定性优先”又调整了去重/严格模式/边界，见 14.5.4；
上面的耗时只是速度参考，目前默认严格模式会多开几篇边界旧文。

### 14.5.4 2026-11-29 稳定性优先（默认严格模式）

需求：**不追求速度，核心是一篇不拉。** 因此把“可能漏抓”的捷径都改成“多开一篇确认”：

| 改动 | 原因 |
|---|---|
| 默认 `skip_known_titles=false`：所有候选都点开确认 mid/idx | 标题可能被截断/相似，按标题跳过可能把新文章当旧文。按标题跳过改为可选开关 |
| 卡片去重：同一屏 `(屏幕摘要, 纵向位置)`；最近 3 篇标题片段只排序 + 当前屏屏蔽 | 打开文章后阅读数变化会让整屏摘要变，单纯按位置会反复点同一篇；最近标题片段只延后/屏内屏蔽，不做全局相似跳过 |
| 到顶/到底/OCR 缓存改用逐像素 blake2b 摘要（裁剪顶部 9%，避开状态栏时间/网速） | 24x32 二值指纹可能把“中间”与“到顶/到底”判成同一屏，导致少扫；逐像素摘要不会误判 |
| 边界：有新增时 2 篇更早即停；本轮还没有新增时放宽到 6 篇；首抓同样 | 防止多篇置顶旧文挡在时间线前面，提前收工导致新文永远抓不到 |
| 认不出卡片也只小步翻，取消 70~80% 大跳 | 整屏封面后面可能还有新文章；小步翻给 OCR 多次机会，宁可多滚几次 |
| 无进展退避对 `new==0` 一律启用（2026-12-02） | 只对 `page_fails>0 且 pages_ok==0` 退避时，OCR「余下 N 篇」误读/单卡确认失败会导致每 20~50 分钟无限重跑；现在连续 3 次无进展就顺延到明天 |
| `/json` 超时恢复 1.2s | 慢响应丢一次轮询就可能少一个页面，稳定性优先 |

代价：无新增的一轮最多多点 6 篇边界旧文；按标题跳过只作为可选的速度模式。
回归测试 28 个（18 水位线/严格模式 + 3 提醒 + 7 视觉/导航），
含“两篇置顶旧文不挡新文”“首抓同样”“严格模式会点开已知卡片”“空屏不做大跳”。

### 14.5.5 2026-11-30 GitHub 自动发布（历史）

> 2026-12-01 曾短期改走 Cloudflare Worker HTTP；2026-12-05 起只保留 GitHub Contents API。
> 下面是当时的 GitHub/SSH 方案记录，仅作历史。

目标：手机生成的 XML 直接进 `git@github.com:Expost/wxrss.git`（远端已有 19 个以中文公众号名命名的 XML）。

**手机环境**（这台 ROM 的特殊处理）

- Termux 的 `pkg`/`apt` 以 root 运行被禁止；`com.termux` 这个 UID 解析外网域名也失败（root 正常）。
  因此用 root 从 Termux 仓库下载 `git_2.56.1_aarch64.deb`，`dpkg-deb -x` 到 `$PREFIX`；
  `libcurl/libexpat/libiconv/openssl/pcre2/zlib/less` 已装。
- 复制本机 `~/.ssh/id_rsa`（无 passphrase，已授权 `Expost`）到手机 `~/.ssh/id_rsa`。
- `~/.ssh/config` → `ssh.github.com:443`；仓库 `core.sshCommand` 用
  `env -u LD_LIBRARY_PATH /system/bin/ssh -F ...`（Termux 的 libssl 会遮蔽系统 ssh 的 libcrypto）。
- 克隆到 `~/wxrss`，分支 `main`。

**发布逻辑（`mobile/publish.py`）**

`feed/<slug>/rss.xml` → `<公众号名>.xml`：`git pull --rebase --autostash` →
去掉 `lastBuildDate` 后比较 → 无变化不提交 → 有变化则 copy + `commit "update rss: <name>"`
+ `push origin main`。发布失败只写日志，不影响抓取；本地提交保留，下一轮 pull 后一起推。
开关：`config.json` 的 `publish_enabled`（默认 `true`）。

已推送：`543ed43` 初始 5 个源、`60f13df` 果壳、`5ffa8bc` 差评X.PIN；
远端另外 14 个源的文件未动。

### 14.5.6 2026-12-01 按更新(mid)分组重写判定

背景：从 11-27 起 5 个号反复「新增 0 篇 · 未扫描完」，日志里 20~50 分钟一轮。旧判定把
“当天日期/水位线/标题命中/连续 2~6 篇边界”混在一起，导致：
- 读到昨天/置顶旧文就停，新文在后面永远不到；
- 库里已有会把边界计数清零，永远凑不够停止条件；
- 单轮篇数上限/超时让“抓完”永远不成立，hit_limit 又排补跑。

新算法（详细表见 14.3）：
1. 同 `mid` 为一组；组内所有出现的卡片都确认过才算完整。
2. 首次 `prefix=0/floor=0`：完整抓 3 组后初始化 `prefix=第1组mid`、`floor=第3组mid`；
   第 4 组第一张卡只打开确认边界，不入库。
3. 日常：完整组 `mid > prefix` 继续；`mid <= prefix` 到达上次完整前缀，停止并推进 prefix。
4. 组不完整 / 超时 / 页面或取数失败：本轮不算完成，prefix/floor 不变。
5. 删除 `max_n`/`max_per_run` 和所有标题/日期/连续篇数判断；只受 20 分钟时长限制。
6. `accounts` 新增 `prefix_mid`、`init_floor_mid`；旧库启动时自动 ALTER TABLE。
7. 测试改为 9 个组状态用例：首抓 3 组、首抓不足 3 组、日常到前缀、日常到底、组不完整、
   首卡失败、通道熔断、已知组仍点开、同屏位置去重。

部署：`scripts/deploy_mobile.sh` 推送并重启；已核对手机端 3 个文件 SHA-256 与工作目录一致。
手机 DB 迁移成功；差评X.PIN 真机验证：打开 14 篇、新增 5 篇、初始化 prefix=2654711577 / floor=2654711169，
单轮 9 分 04 秒完成，发布成功；其余 4 个号 prefix/floor 仍为 0，等下一次运行初始化。

### 14.5.7 2026-12-01 全文进 RSS + 图文消息短标题

**全文**

- `werss/article.py`：`JS_EXTRACT` 从 `#js_content`（fallback `.rich_media_content`）取
  `content_text` / `content_html`；克隆节点后移除 `script/style/iframe/noscript`，把
  `img[data-src]` / `data-original` 换成绝对 `src`，`a[href]` 也补成绝对地址。
- `articles.content_html`：新列；`Store.__init__` 对旧库自动 ALTER；`save()` 写入，`enrich()`
  给已存在但还没正文的行补正文/修正旧标题。
- `werss/rss.py`：根节点加 `xmlns:content`，item 输出 `content:encoded` CDATA；
  `]]>` 做转义，XML 控制字符过滤。旧行没有正文时，如果标题里是被误存的正文，把它回填到 content。
- 手机端和服务器端共用同一份 `JS_EXTRACT`，所以 `werss.article.extract` 和 `mobile.engine.extract`
  都会带正文。
- 真机验证（L先生说，2026-12-01 00:47~00:49）：打开 9 篇、新增 0 篇，初始化
  `prefix=2247488999 / floor=2247488996`；`mid=2247488991` 的旧行由 `Store.enrich()` 补成
  `[图文] 如果你平时跟 AI 聊得比较多，可以试试给它这么一个提示词：`，`content_html=3235` 字；
  RSS 已输出 `content:encoded`（6 条 item 共 126 KB）。

**图文消息（L先生说实测）**

2026-12-01 真机取 `mid=2247488991`：

| 项 | 结果 |
|---|---|
| `#activity-name` / `h1.rich_media_title` / `.rich_media_title` | 都不存在 |
| `meta[property=og:title]` | 1020 字，就是整段正文，且换行是字面量 `\n` |
| `#js_content` | 1012 字纯文本 / 3235 字 HTML |
| 旧行为 | 把 og:title 当标题，RSS 标题是一整段正文 |

新标题策略：

1. 有正式标题（`#activity-name`/h1/rml，短且单行）原样保留。
2. 无正式标题、og:title 超长/含换行/与正文开头相同 → 视为“无标题”；
   标题 = `[图文] ` + 正文第一行（≤60 字，优先在 `。！？；` 截断）。
3. 正文也没有 → `[图文] 账号 MM-DD 图文消息`。
4. `werss/rss.py` 渲染时也会对旧标题做同样清洗，所以旧 RSS 不会继续显示超长标题。

**限制**

- 旧文章只有在被重新点开（正常分组扫描会点开 prefix 附近的文章）时才补正文；
  更早的行不会主动回溯。RSS 对这类行保留链接/时间，没有正文。
- 图片地址换成 qpic 的绝对 URL，阅读器是否带 Referer 取决于阅读器；必要时后续加图床代理。
- 视频号/小程序卡片只保留页面里的链接/占位，不做下载。

### 14.5.8 2026-12-01 单 APK（root，去掉 Termux 依赖）

- 新增 `apk/`：Android 原生壳（Java）+ 内置 Python 3.14 运行时 + 现有 `mobile/`/`werss/` 代码 + OCR 模型。
- 首次启动解压运行时到 `/data/data/com.expost.werss/files/`，以 root 启动 `python -m mobile.web`；
  原生 Android 界面通过 `http://127.0.0.1:18765` 调本机 API，不需要 Termux。
- `mobile/device.py` 修复：APK 的 `LD_LIBRARY_PATH/PYTHONHOME` 不再传给 `su -c` 的
  `screencap/input/wm/dumpsys`，否则系统二进制会加载 Termux 库而失败。
- 真机验证：APK 首次启动解压、原生界面显示、root 截图/点击、进入公众号、打开文章、CDP 取数均成功；
  `测试` 抓到 1 篇，`立即抓取` 打开 3 篇、新增 0 篇、扫描完成。
- 0.8.0 改成微信风格原生列表：右上角 ⋯ 菜单、账号右侧操作、文章列出发布时间/抓取时间/URL；
  账号支持多个每日抓取时间。抓取失败或微信调试通道失效时，Python 通过显式广播交给
  `NotificationReceiver` 发高优先级通知。前台服务常驻一条低优先级状态通知。
- Java 侧增加 `/api/health` 健康检查和 supervisor：Python 退出或无响应时自动重启并通知；
  抓取失败/调试异常仍由 Python 广播。
- 现状：APK 约 106MB，内置运行时解压约 265MB；默认端口 18765；默认关闭 GitHub 发布。
- 已去掉 `scipy`/`pip`，OCR 连通域改为纯 numpy；仍保留 `numpy`/`onnxruntime`/`PIL`/`pypinyin`。
- 仍需 root；文章列表/导航依赖微信 8.0.63 和 1080×2160 校准；APK 升级不会自动覆盖已有 app 代码。

### 14.6 运维速查

| 要做的事 | 命令 / 入口 |
|---|---|
| 打开 App | 桌面 werss / `adb shell am start -n com.expost.werss/.MainActivity` |
| 阅读器订阅 | `https://raw.githubusercontent.com/<owner>/<repo>/main/<公众号名>.xml` |
| 改完 Python 代码 | 构建 `apk/scripts/build_apk.sh` 后 `adb install -r apk/build/werss.apk`；或临时 push 到 `/data/data/com.expost.werss/files/app/` 后重启 Python |
| 重启服务 | `adb shell su -c "kill \$(pidof python3.14)"`（Java supervisor 自动拉起） |
| 看这次抓了什么 | App「抓取记录」→ 点开某一次；或 `GET /api/runs?id=` |
| 看某号已入库 | App 账号卡片上的「记录」；或 `GET /api/articles?slug=` |
| 看系统日志 | App「系统日志」；或 `/data/data/com.expost.werss/files/app/web.log`、`GET /api/log` |
| 看通道异常提醒 | App 顶部红色横幅；或 `GET /api/state` 的 `alert` 字段、`files/app/alert.json` |
| 强制重抓某号 | App「立刻抓取」（走完整流程并入库） |
| 只测不存 | App「测试」（只取最新 N 篇，不写库） |
| 查 WebView 调试通道 | `su -c "cat /proc/net/unix \| grep devtools"`；微信 socket 的 `/json/version` 应为 `Chrome/142`，`/json/list` 能列出 `mp.weixin.qq.com/s?` |
| 重开 inspector | 微信里打开 `http://debugxweb.qq.com/?inspector=true`（清数据/迁移后必做一次） |
| 看分组状态 | `adb shell su -c "sqlite3 /data/data/com.expost.werss/files/app/werss.db 'select slug,prefix_mid,prefix_ts,init_floor_mid,init_floor_ts from accounts'"`；均为 0 表示下次运行会初始化 |
| 手动补发一次 | `POST /api/run {"name":"<名称>"}`（APK 内本机 API，会写 feed 并发布） |
| 关闭自动发布 | `config.json` 加 `"publish_enabled": false`，重启服务 |
| 发布失败排查 | `/data/data/com.expost.werss/files/app/web.log` 搜「发布」；检查 `git_repo` / `git_token` / `git_path` 和 GitHub 仓库权限 |

### 14.7 已知限制

1. **手机 IP 没固定**：DHCP 目前稳定给 192.168.2.189，但换路由/清租约会变。建议路由器按 MAC
   `26:26:16:09:81:a8` 做静态绑定。
2. **Python/ADB 通知发不出**：这套 ROM 上 `cmd notification post` 报 NotificationService NPE（建 channel 时
   空指针）。抓完的提示只有振动（成功两下/失败一下）+ 网页顶部提示条；调试通道失效另有
   Web UI 持久红色横幅 + 三组振动/白灯闪（见 14.3）。
3. **微信改版即失效**：所有坐标/activity 名/layout 都基于 8.0.63 实测，微信一升级就要重新校准。
   A-Z 索引、底部 tab、卡片结构三处最敏感。
4. **APK 保活**：前台服务常驻低优先级通知；Java supervisor 每 10 秒探 `/api/health`，
   Python 退出或连续 3 次无响应会自动重启。系统极端省电/杀后台时仍可能被停，需允许自启动。
5. **同名公众号风险**：导航靠列表里的精确 / 归一化 / 包含（名字 ≥4 字）三级名字匹配，若存在同名号会点错，
   靠进主页后的标题校验兜住（会报「当前页面不是 X」）。
6. **WebView 调试开关会丢**：`debugxweb` 只跨微信进程重启保留；微信清数据/数据迁移/恢复后需要重新打开一次。
   代码不会自动打开；本次实测用 ADB intent 尝试可以恢复（见 14.5.2，尚未复现验证），否则手动打开。
   判断方法见 14.6。
7. **组状态机的代价**：为了不漏，所有候选卡片都会点开确认；新号首次初始化只抓最近 3 次更新。
   单轮没有篇数上限，只受 20 分钟预算限制；如果账号文章极多且更新组很大，可能一次跑不完，
   此时 prefix/floor 不动，下一轮从顶部重扫（不会把未确认的组当完整）。
8. **OCR 标题抖动仍可能多开**：同一篇在打开后阅读数变化、OCR 标题变体多时，可能被多开几次确认；
   已用“最近标题片段排序 + 当前屏屏蔽 + 滚动解除”压低，但不保证只开一次。不会丢文章，只消耗单轮预算，靠补跑收敛。
9. **旧文章正文不回溯**：`content_html` 只在新抓取的文章、或已存在但之后被重新点开的文章上补；
   更早的行没有正文。需要全量回填时另写一次性任务逐篇打开。
10. **发布依赖 token**：GitHub 模式用 `git_repo` + `git_token`（Fine-grained PAT，Contents 读写）。
    Token 泄露后要立即轮换并同步手机配置。发布失败只写日志，不影响本地抓取/RSS。

### 14.8 下一步（可选，未排期）

- 把服务器版 `werss/run.py` 迁移到手机端的分组状态机（prefix/floor，目前两套行为不一致）
- 不再按天跳过；后续只保留补跑/失败退避
- 长时间失败用邮件或外部推送告警（Python/ADB 通知不可用；APK 自身已用 NotificationManager 发通知，见 14.7）
- 服务器版与手机端共用一套 config，避免两边配置漂移
- 若微信改版：先用 `mobile.cli doctor` + 截图确认页面结构，再改 `discover` / `profiles`
