> **仓库整理说明（2026-12）**：当前主线是 `apk/`。文中出现的 `mobile/`、`werss/`、`tests/`、`scripts/` 路径属于历史布局，源码已归档到 `backup/phone/`、`backup/server/`、`backup/tests/`，仅作参考。

# 从零实现：微信公号抓取 + RSS（实现说明）

> 目标读者：会 Python 基本语法（函数、类、异常、文件读写），但没有做过 Android 自动化 / OCR / 浏览器调试的开发者。
> 读完并按顺序做完，你能得到一个「用真手机模拟人工操作、定时抓指定公众号文章、产出 RSS」的完整程序。
> 项目现状与踩坑记录见 [ARCHITECTURE.md](ARCHITECTURE.md)；本文只讲**怎么从零写出来**。

> **2026-12-01 算法变更**：手机端已改为「按更新(mid)分组 + prefix/floor」状态机，**没有单轮篇数上限**，
> 也不再用日期/标题/连续几篇做边界。本文第 9 节（水位线、9.5 判定表、9.6 主循环、9.8 边界确认）
> 保留的是旧版/服务器版思路，作为理解“为什么需要状态机”的历史材料；**当前手机实现以
> [ARCHITECTURE.md 第 14.3 节](ARCHITECTURE.md) 的判定表为准**。

---

## 0. 先看清成品长什么样

一台 Android 手机（已 root、无锁屏）放在桌上，插着充电线。手机里跑一个 Python 服务，
它每天在固定时间（±随机抖动）自己打开微信，进到某个公众号的主页，
把新发布的文章逐个点开，读出**标题 / 发布时间 / 链接**，存进 SQLite，
再把每个号最近 50 篇渲染成一个 rss.xml，通过局域网 HTTP 暴露出去。

整个过程没有 root 微信、没有 hook、没有抓包，屏幕上看到的就是「有人在点手机」。

程序分十层，每层只依赖下一层：

```
调度层   scheduler_loop（每分钟看谁到期）
  ↓
任务层   worker_loop（单线程队列，跑一个号）
  ↓
引擎层   run_account（进入主页 → 遍历卡片 → 点开 → 判断新旧 → 阅读 → 返回）
  ↓
导航层   ensure_home / open_subscription_list / find_and_open（从微信任意位置走到某号主页）
  ↓
解析层   profiles.parse（从 OCR 结果里切出「文章卡片」）
  ↓
视觉层   read / tap / swipe / scroll（截图 + OCR + 点击）
  ↓
OCR 层   LiteOCR（检测框 + 识别文字）
  ↓
设备层   su -c screencap / input tap / input swipe / dumpsys
  ↓
Android  root shell
```

旁边还有两条独立的通道：

- **取数通道（CDP）**：点开文章后，不走 OCR，直接连微信内置浏览器的调试端口，用 JS 读 DOM。
- **存储通道（SQLite + RSS）**：所有文章落库，rss.xml 每次由库全量重建。

---

## 1. 三个必须先想清楚的问题

### 1.1 为什么不能用接口

微信没有公开的文章列表接口。各种第三方方案（RSSHub 的 wechat 路由、wewe-rss）依赖
「微信读书」「公众号平台」的非官方接口，需要登录态，随时会失效，而且加不了任意公众号。

### 1.2 为什么不能用无障碍（uiautomator）

Android 的 `uiautomator dump` 能把界面导成 XML，理论上最省事。但实测：**微信里 dump 出来的树只有 1 个 0×0 的节点**。
微信把界面画在自绘的 Surface 上，无障碍树是空的。同理，`dumpsys window` 也拿不到控件坐标。

所以识别控件只剩一条路：**截图 + OCR + 按坐标点击**。

### 1.3 为什么必须点开文章

公众号主页（ContactInfoUI）是原生页面，没有 DOM，OCR 只能读到标题文字，
读不到链接，也读不到 `mid`（文章的唯一序号）。

而点开文章后，页面是微信内置浏览器（XWeb，本质是 Chromium），
**只要打开调试开关，就能用 Chrome DevTools 协议（CDP）远程执行 JS**，一次拿到
标题、发布时间、`__biz` / `mid` / `idx`、完整 URL。

所以流程必然是：OCR 找到卡片位置 → 点进去 → CDP 取数 → 返回列表。

---

## 2. 环境准备

### 2.1 手机侧

| 项 | 要求 | 怎么确认 |
|---|---|---|
| 系统 | Android 10 左右，已 root（Magisk） | `su -c id` 输出 `uid=0` |
| 锁屏 | 关闭（否则每步都要解锁） | 设置 → 安全 → 屏幕锁定 = 无 |
| 微信 | 固定版本，关掉自动更新 | 设置 → 通用 → 自动下载/更新 全关 |
| Termux | F-Droid 版（和 Termux:Boot / Termux:API 同签名） | `termux-info` |
| 屏幕 | 记住分辨率，后面所有坐标都基于它 | `wm size` → 1080x2160 |

Python 依赖（Termux 内 `pkg install python numpy scipy`，再 `pip install pillow onnxruntime pypinyin`）：

- `pillow`：截图解码、裁剪、缩放
- `numpy` + `scipy`：OCR 检测后处理（连通域）
- `onnxruntime`：跑 OCR 模型
- `pypinyin`：算公众号名字的拼音首字母，用于点右侧 A-Z 索引条

### 2.2 模型文件

用 PaddleOCR 的 PP-OCRv4 中英文模型（det + rec，各约 4~5MB），转成 onnx 即可，
放在 `~/werss_app/models/{det.onnx, rec.onnx}`。

关键点：**rec 模型的 onnx metadata 里带 `character` 字段**，是逐行分隔的字表。
取法：`session.get_modelmeta().custom_metadata_map["character"].split("\n")`。

### 2.3 目录结构（手机上的运行目录）

```
~/werss_app/
  mobile/        # 手机端专有代码：device / vision / cdp / engine / web / ui.html
  werss/         # 通用代码：discover / profiles / article / store / rss / ocr_lite
  models/        # det.onnx rec.onnx
  feed/          # 生成的 rss（每号一个子目录）
  config.json    # 公众号列表 + 计划时间
  werss.db       # SQLite
  runs.jsonl     # 每次抓取的详细日志
```

`werss/` 这一份代码服务器端和手机端共用，所以逻辑只写一次。
---

## 3. 设备层：只用 shell 命令控制手机

所有操作都是 `su -c "命令"`，Python 用 `subprocess.run` 执行。封装成一个类：

```python
import subprocess, io
from PIL import Image

class LocalDevice:
    def sh(self, command: str, binary: bool = False, timeout: float = 40.0):
        p = subprocess.run(["su", "-c", command], capture_output=True, timeout=timeout)
        return p.stdout if binary else p.stdout.decode("utf-8", "replace")

    def screencap(self) -> Image.Image:
        data = self.sh("screencap -p", binary=True)   # PNG 二进制，别 decode
        if not data.startswith(b"\x89PNG"):
            raise RuntimeError("screencap 失败")
        return Image.open(io.BytesIO(data)).convert("RGB")

    def tap(self, x, y):      self.sh(f"input tap {int(x)} {int(y)}")
    def swipe(self, x1, y1, x2, y2, ms): self.sh(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(ms)}")
    def keyevent(self, code): self.sh(f"input keyevent {code}")      # 4 = BACK, 224 = WAKEUP
```

几个必须知道的细节：

1. **`screencap -p` 一定要按二进制读**。一旦 decode 成 str，PNG 就废了。
2. **`wm size` 的输出要先正则再取最后一个匹配**，因为可能同时有 `Physical size` 和 `Override size`。
3. **判断屏幕是否亮着**：`dumpsys power | grep mWakefulness`，值 `Awake` 才是亮屏。
   和真人一样，先 `input keyevent 224`（WAKEUP）再操作，必要时 `wm dismiss-keyguard`。
4. **前台 Activity**：`dumpsys activity activities | grep mResumedActivity`，正则取 `包名/类名`。
   注意这条命令在一些 ROM 上要写全 `activities`，只写 `dumpsys activity` 可能没输出。
5. **每条命令都要有超时**（40 秒足够）。手机卡住时 Python 不能跟着卡死。

### 3.1 为什么不用 adb

服务器版是 `adb shell`，手机端是本地 `su -c`。两者的封装刻意保持同一套方法名
（`shell/tap/swipe/keyevent/current_activity/screen_size`），这样上面几层代码完全共用。

---

## 4. OCR 层：从截图到「文字 + 坐标」

### 4.1 整体流程

```
截图 (1080x2160)                        PIL.Image
  ↓ 等比缩放到短边 736、长宽补到 32 的倍数   检测模型输入
  ↓ det.onnx  → 概率图 (H/32, W/32)      每个像素表示「这里是不是文字」
  ↓ 阈值 0.3 二值化 + 连通域（scipy.ndimage.label）
  ↓ 每个连通域取外接矩形，按面积/周长外扩 1.6 倍（unclip），合并同一行的碎片
  ↓ 回到原图坐标，逐框裁剪
  ↓ rec.onnx → 每帧 (T, num_classes) 概率序列
  ↓ CTC 贪心解码 → 文本 + 置信度
结果：[Item(text, score, left, top, right, bottom), ...]
```

### 4.2 预处理：模型只认一种格式

```python
def _norm(img: np.ndarray) -> np.ndarray:
    x = img.astype(np.float32) / 255.0      # 0~255 → 0~1
    x = (x - 0.5) / 0.5                     # → -1~1（PaddleOCR 的训练约定，别改）
    return np.transpose(x, (2, 0, 1))[None, ...]   # HWC → CHW，再加 batch 维
```

`(2,0,1)` 是把「高、宽、通道」变成「通道、高、宽」；`[None]` 在最前面加一维 batch。
模型期待 `(1, 3, H, W)`，少一维直接报错。

### 4.3 检测：连通域代替多边形拟合

标准 PaddleOCR 的检测后处理是 DB（Differentiable Binarization）+ 多边形拟合 + 非极大值抑制。
手机上没装 opencv，我们就用 `scipy.ndimage.label` 做 8 邻域连通域，取轴对齐外接框。

```python
from scipy import ndimage

prob = det.run(None, {"x": _norm(canvas)})[0][0, 0]     # (H/32, W/32)
bitmap = prob > 0.3                                      # text_thresh
labels, n = ndimage.label(bitmap, structure=np.ones((3, 3), dtype=int))

for sl in ndimage.find_objects(labels):
    ys, xs = sl
    bh, bw = ys.stop - ys.start, xs.stop - xs.start
    if bh < 4 or bw < 4:            continue      # 噪点
    if prob[ys, xs].mean() < 0.5:   continue      # box_thresh：整块平均置信度
    d = bw * bh * 1.6 / max(2 * (bw + bh), 1)     # unclip：按 面积/周长 估外扩距离
    ...把框外扩 d，再按缩放比例映射回原图
```

为什么要外扩？检测模型输出的其实是「文字核心区」，紧贴文字的话首尾笔画会被裁掉。
外扩距离按 `面积 × 系数 / 周长` 估，等价于「框越大扩得越多」。

为什么要合并？一个汉字可能被切成两块连通域，识别时就成了两个框。合并条件：
垂直重叠超过 60%、水平间隙小于 0.9 倍字高。

### 4.4 识别：定高、限宽、补零

rec 模型要求输入高 48，宽按比例缩放，最长 320，不足的部分补黑（0）。

```python
nw = min(max(1, int(round(w * 48 / h))), 320)
im = Image.fromarray(crop).resize((nw, 48), Image.BILINEAR)
arr = np.zeros((48, 320, 3), dtype=np.uint8)
arr[:, :nw, :] = np.array(im)         # 右边补黑
pred = rec.run(None, {"x": _norm(arr)})[0][0]    # (T, C)，T 通常 40
```

### 4.5 CTC 贪心解码（最容易写错的一步）

识别模型输出的是**时间步 × 字符类**的概率，没有做对齐。CTC 的贪心解码规则：

1. 每个时间步取 `argmax`
2. 连续相同的合并成一个
3. 去掉 blank（索引 0）

```python
idx  = pred.argmax(axis=1)
prob = pred.max(axis=1)
chars, confs, prev = [], [], -1
for i, k in enumerate(idx):
    if k != prev and k > 0:          # 去掉重复的、去掉 blank(=0)
        chars.append(self.chars[k])
        confs.append(float(prob[i]))
    prev = k
text = "".join(chars)
score = sum(confs) / len(confs) if confs else 0.0
```

### 4.6 字表差一位的坑（一定要看）

模型的类别数 = 字表长度 + 1（blank）。**class k 对应 `chars[k-1]`**，不是 `chars[k]`。
如果直接 `chars[k]`，所有文字都会往后错一位，中文直接变乱码。正确做法：

```python
meta = rec.get_modelmeta().custom_metadata_map
self.chars = [""] + meta["character"].split("\n") + [" "]
#             ↑ blank            ↑ 真实字表        ↑ 末尾空格类（有些版本有）
```

这个 bug 的表现很有迷惑性：识别出来的字「看着像中文但都不对」，
当时排查了很久，最后是把模型 metadata 打印出来逐位比对才定位到。

### 4.7 性能：瓶颈在「框的数量」

实测（Celeron N2940，无 AVX）：一整屏 1080×2160、20+ 个文本框，识别要 16~20 秒；
换成自写的 lite 版、4 线程，手机（骁龙 660）只要 **4.9 秒**。

优化思路，按收益排序：

1. **少识别**：很多判断只需要屏幕的一小条，用 `crop=(left, top, right, bottom)` 只截那一块。
   比如判断「是不是微信首页」只看底部 14% 的高度，只要 1~2 秒。
2. **少跑模型**：能缓存的结果就缓存（同一屏指纹、当前 activity）。
3. **多线程**：`SessionOptions.intra_op_num_threads = 4`。

### 4.8 输出结构

```python
class Item:
    text: str
    score: float
    left: int; top: int; right: int; bottom: int

    @property
    def cx(self): return (self.left + self.right) // 2     # 中心点
    @property
    def cy(self): return (self.top + self.bottom) // 2
    @property
    def height(self): return self.bottom - self.top
```

后面所有层级都只认这个结构：点文字 = 点它的中心。

---

## 5. 视觉层：把「截图 → 找字 → 点击」包成三个函数

```python
def read(self, crop=None):        # 截图 + OCR，返回 list[Item]（crop 时坐标已还原成整屏坐标）
def tap_item(self, item):         # 点 item 的中心偏上一点（避免压到下一行）
def scroll_list(self, h):         # 列表滚动：距离 0.10~0.28h，时长 700~1200ms，都是随机
```

两个细节：

- `tap_item` 不是点正中心，而是 `top + height * random(0.35~0.6)`，
  因为文字框可能和下面的卡片重叠，点偏上更稳。
- 每次点击加 ±5px 的高斯抖动，滚动距离和时长都随机 —— 这是拟人化最便宜的一部分。

---

## 6. 导航层：从微信任意位置走到某个号的主页

### 6.1 为什么要「任意位置」

上一轮结束时微信停在公众号主页（ContactInfoUI），下一轮开始时可能停在任何地方：
聊天列表、某个群聊、朋友圈、甚至桌面（如果中途误触）。
导航函数必须能把状态归一。

### 6.2 判断「回到首页」比想象的难

微信 8.0.6x 里，**所有 tab 页和聊天页的 activity 都是 `LauncherUI`**，
只有会话页（ChattingUI）和公众号主页（ContactInfoUI）是独立 activity。

所以「activity 是 LauncherUI」不能说明你在首页 —— 可能正开着一个群聊。
可靠的判据是**底部 tab 栏**：首页一定有「微信 / 通讯录 / 发现 / 我」四个字，聊天页没有。

```python
def on_home(adb, v):
    if "LauncherUI" not in activity(adb):  return False
    joined = "".join(it.text.strip() for it in v.read(crop=(0, int(h*0.86), w, h)))
    return "通讯录" in joined and "微信" in joined
```

`ensure_home()` 的策略：微信不在前台就先 `am start -n com.tencent.mm/.ui.LauncherUI` 拉起；
在前台就一直按 BACK（每次检查一次），最多 8 次；最后再拉一次兜底。

### 6.3 点 tab 不要用硬编码坐标

最初写的是 `tap(0.375w, 0.96h)`，在换了导航栏配置后直接点空 —— 0.96h 落在系统导航栏上，
于是后面「点公众号行」的坐标点到了聊天列表里的一个群聊，表现就是「进了群聊然后卡住」。

正确做法：**OCR 找「通讯录」两个字再点**，找不到才退回 0.9h 附近的经验值。
点完必须校验：标题栏是不是「通讯录」（只 OCR 顶部 9% 的一条），不是就 BACK 重来。

### 6.4 A-Z 索引条：两点插值

公众号列表右侧有一条 A~Z + # 的索引条，点一下能直接跳到对应字母段。
不需要滑到顶，也不需要往下翻 4 屏，这正是真人的用法。

问题：OCR 认不准单个字母（H 会被认成「工」）。解决：只用两个最稳的锚点 A 和 #，线性插值：

```python
y = y_A + (y_hash - y_A) * (ord(letter) - ord('A')) / 26.0
tap(int(w * 0.972), int(y))
```

实测 A≈545、#≈1673，算出来的 Y≈1586，和 OCR 直接读到的 Y(1584) 只差 2px。

### 6.5 名字匹配：三级匹配

列表里的名字是 OCR 出来的，可能多空格、少标点、全半角不同、大小写不同。所以：

```python
def _norm(s):                      # 归一化：全半角 + 去掉所有非字母数字 + 转小写
    s = unicodedata.normalize("NFKC", s or "")
    return "".join(ch for ch in s if ch.isalnum()).lower()

1) 原文全等  2) 归一化后相等  3) 归一化后「包含」（名字 ≥4 字才启用）
```

只做全等的话，「差评X.PIN」被认成「差评 x.PIN」就永远找不到。

### 6.6 进主页要两步

在公众号列表里点一个号，进入的是**会话页**（ChattingUI），不是主页。
还要点右上角的「人像」按钮（0.935w, 0.065h）才进 ContactInfoUI。

这两步都要校验 activity，点错了（比如点进群资料页）就退两层回列表重来，
不要在错误的页面上继续滑。
---

## 7. 解析层：从一屏 OCR 结果里切出「文章卡片」

公众号主页的时间线长这样（从上到下）：

```
作者精选                       ← 置顶/合集区，不是时间线
  [封面] 标题一行标题二行
  阅读10万+ 赞786
昨天                           ← 日期分区标记，时间线从这里开始
  [封面] 标题...
  阅读3.2万 赞88
  [封面] 另一篇...
  阅读1.1万 赞12
余下2篇                        ← 一次群发超过 3 篇时出现的展开按钮
```

解析规则（`profiles.parse`）：

1. **按 y 从上到下排序**，去掉状态栏（top<80）和最底部导航（bottom>0.985h）
2. 遇到「今天/昨天/前天/X月X日/周X」→ 进入时间线（`in_timeline = True`）
3. 遇到「作者精选/置顶/精选」→ 退出时间线（置顶区不参与）
4. 遇到「阅读N/赞N/余下N篇/更多消息」→ **前面的缓冲区确认成一张卡片**
5. 其它文字进缓冲区；如果和上一条纵向紧邻且横向重叠，认为是同一标题的第二行，继续拼接
6. 缓冲区超过 4 行就丢弃（防止把整段正文当成标题）

最关键的规则是第 4 条：**只有后面跟着阅读数的文字才算文章卡片**。
因为封面图里的水印、图注、栏目名也会被 OCR 认出来，它们后面没有阅读数，全部丢掉。

```python
def flush(confirmed=False):
    if buf and in_timeline and confirmed:
        title = "".join(i.text for i in buf).strip()
        cards.append(Card(title, buf[0].cx, (top+bottom)//2, top, bottom))
```

### 7.1 「余下 N 篇」必须点开

一次群发超过 3 篇时，列表只渲染前 3 篇 + 一行「余下 2 篇」。不点开就永远看不到后面几篇，
而且这些文章会被水位线跳过（后面讲水位线时会解释为什么是**永久丢**）。

所以主循环每一轮都先找这行字，找到就点，然后重新识别：

```python
more = next((it for it in items if it.text.strip().startswith("余下")), None)
if more and (more.text, more.cy) != last_more:      # 记住上次点的位置，防止原地死循环
    v.tap_item(more); time.sleep(1.4); continue
```

### 7.2 展开后是「紧凑行」

展开后的条目排版变了：标题在**右侧**、字号更小、没有封面。OCR 结果常常只出 1~2 个字，
而且 x 坐标在 900+（正常卡片标题在 400 左右）。所以过滤条件要放宽：

```python
cards = [c for c in parse(items, w, h)
         if c.title.strip() and c.x < w * 0.98
         and not (len(c.title.strip()) <= 2 and c.x < w * 0.5)   # 排掉左侧大头像
         and not _pos_tried(tried_cards, screen_sig, c.y)         # 同屏同位置才算点过
         and _tkey(c.title) not in blocked_titles]                # 确认重复后当前屏屏蔽
```

标题折行后，OCR 会把第二行也当成一张卡，点开发现是同一篇，白跑一趟。
早期用「标题包含」排掉碎片，但那会把**标题相似的另一篇文章**误判成已点过而漏抓；
现在同一屏按 `(逐像素摘要, 纵向位置)` 去重（位置差 80px 内视为同一张）。
打开文章后阅读数会变、整屏摘要会变，所以再加一层：最近 3 篇打开的标题片段只把候选
**排到后面**（有正常候选先点正常），确认重复后再在当前屏屏蔽这个标题，向下滚动/展开即解除。
不按标题相似直接跳过；最坏情况是多开一次确认。

---

### 7.3 列表页按标题跳过旧文（可选速度模式，默认关闭）

> **2026-11-29 起默认 strict：`skip_known_titles=false`，不按标题跳过，所有候选都点开确认。**
> 下面这段只在你手动把 `skip_known_titles` 设为 `true` 时生效。默认模式下漏抓风险优先于速度。

只靠水位线判断，就必须把每张卡片点开才知道 mid —— 于是每一轮都会把已经入库的文章「点开一眼再退出」。
这既是多余的十几秒开销，也是明显不像人的行为。列表页的标题已经足够判断：

```python
# 开跑前把库里的标题读出来：归一化标题 -> (mid, idx, has_ts)
# has_ts 是"库里这条有没有发布时间"：没有的不能跳过，得点开一次补回来
known = {norm(r['title']): (r['mid'], r['idx'], bool(r['publish_ts']))
         for r in store.articles(slug, limit=400) if len(norm(r['title'])) >= 6}

def match_known(card_title):
    t = norm(card_title)                      # 去空格/标点、全半角、大小写
    if len(t) < 6:  return None               # 太短不做判断，宁可点开
    hit = known.get(t)
    if hit is None and len(t) >= 14:          # 列表折行截断：库里的标题以它开头
        hit = next((v for k, v in known.items() if k.startswith(t)), None)
    if hit is None:  return None
    if not hit[2]:   return None               # 库里缺时间：照常点开，让 refresh_meta 补
    return (hit[0], hit[1])
```

命中就直接跳过，不点开；同时用反查到的 `(mid, idx)` 更新本轮 `scan_max` ——
**否则跳过就永远推不动水位线**（跳过时拿不到 mid）。—— 这是**可选速度模式**的行为；
默认严格模式不跳过，水位线只由点开确认过的文章推进。

`old_skips` 同时统计两种情况：标题命中跳过、点开后发现库里已有。连续 6 篇就算走到边界。

**默认严格模式（推荐）**：不做上面的标题匹配，所有候选都点开确认 mid/idx；水位线只从点开确认过的
文章推进。无新增的一轮最多多开 6 篇边界旧文，换来“标题相似/截断不会漏”。
点开后判定「库里已有」时还会调用 `store.refresh_meta()`，把早期存下的缺时间行补上。

两个阈值是刻意保守的：

- 完全相等要求 ≥6 字：4 个字的标题（如「闲聊」）可能隔几天重复，不能当证据；
- 前缀匹配要求 ≥14 字：`今日最佳：…`、`这是今天的其他大新闻！` 这类系列名雷同，
  只认出后半截时**不做任意包含匹配**，否则会把新文章误判成旧文 —— 漏一篇的代价远大于多点一次。

效果：无新文章时 0~2 次点开、约 30~60 秒扫完；有 3 篇新文时只点开这 3 篇加边界那 1~2 篇。
历史遗留的缺时间行会在被重新遇到时自愈；同一 mid 兄弟篇时间必然相同，离线回填脚本见
`scripts/fix_missing_time.py`。

---

## 8. 取数层：CDP 读到文章的真实信息

### 8.1 打开调试开关

微信内置浏览器（XWeb）默认关调试。在微信里打开 `http://debugxweb.qq.com/?inspector=true`，
看到提示就说明开了。这个开关**跨微信进程重启保留**，但**微信清数据/数据迁移/恢复后会丢**，
需要重新打开一次（2026-11-27 就发生过一次，见 ARCHITECTURE 14.5.2）。

判断是否生效：微信的 devtools socket 在 `/json/version` 里应返回 `Chrome/142`（XWeb）；
如果返回 `Chrome/100`（AOSP WebView）且 `/json/list` 恒为 `[]`，说明开关是关的。

2026-11-29 实测：用 `am start -n com.tencent.mm/.plugin.webview.ui.tools.WebViewUI --es url
"http://debugxweb.qq.com/?inspector=true"` 也能恢复（页面显示白屏，但随后 xweb socket 变为
`Chrome/142`）；白屏不能作为失败判断。该路径未复现验证，优先手动打开。

打开后，系统里会出现名为 `webview_devtools_remote_<pid>` 的抽象 unix socket。

### 8.2 找到 socket

```bash
cat /proc/net/unix | grep devtools_remote
# @webview_devtools_remote_12345
# @webview_devtools_remote_67890     ← 微信有两个 xweb 进程，两个都要试
```

### 8.3 连抽象 socket

抽象 socket 的名字前面有个 `\0`，Python 里就是字符串 `"\0" + name`：

```python
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(1.5)
s.connect("\0" + name)
```

普通 Termux 用户连不上（SELinux 限制 `untrusted_app` 连别的应用的 socket），
必须整个 Python 以 root 跑：`su -c "python -m mobile.web"`。

### 8.4 拿页面列表：unix socket 上发 HTTP

CDP 的 `/json` 就是一个普通 HTTP 接口，只是跑在 unix socket 上：

```python
s.sendall(b"GET /json HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
data = b""
while chunk := s.recv(8192):   data += chunk
head, _, body = data.partition(b"\r\n\r\n")
pages = json.loads(body)      # [{id, url, webSocketDebuggerUrl, ...}, ...]
```

注意 `timeout=1.2`：无关的 socket 会卡住不返回，等它 6 秒整个流程就废了。

### 8.5 自己实现最小 WebSocket 客户端

执行 JS 要走 WebSocket。标准库没有，直接手写 60 行：

```python
class WS:
    def __init__(self, sock, path):
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((f"GET {path} HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
                      f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                      "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        # 读响应头，确认 101

    def send(self, text):
        data = text.encode()
        header = bytearray([0x81])              # FIN + text frame
        # 长度 <=125 直接放；<=65535 用 126 + 2 字节；否则 127 + 8 字节
        mask = os.urandom(4)                    # 客户端必须加掩码
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + mask + body)
```

接收端要处理：分片（FIN=0）、ping（回 pong）、close。
我们只发 `Runtime.evaluate` 这种短请求，处理这三种情况就够了。

### 8.6 执行 JS 取数

```python
ws.call("Runtime.evaluate", {
    "expression": JS_EXTRACT,
    "returnByValue": True,      # 把 JS 对象转成 JSON 回传
    "awaitPromise": True,
})
```

`JS_EXTRACT` 干的事：

```js
(() => {
  const txt = s => { const e = document.querySelector(s);
                     return e ? (e.innerText || e.textContent || '').trim() : '' };
  const meta = p => { const m = document.querySelector('meta[property="' + p + '"]');
                      return m ? (m.content || '').trim() : '' };
  const p = new URLSearchParams(location.search);
  const title = txt('#activity-name') || txt('h1.rich_media_title') || txt('.rich_media_title')
                || meta('og:title') || meta('twitter:title');
  // .rich_media_meta_text 一个 class 同时装作者和时间，先按日期样式挑
  const dateish = t => /(\d{4}\s*年|\d{1,2}\s*月\s*\d{1,2}\s*日|今天|昨天|前天)/.test(t || '');
  const metaTexts = Array.from(document.querySelectorAll(
                      '.rich_media_meta_text, #publish_time, .rich_media_meta_nickname'))
                      .map(e => (e.innerText || e.textContent || '').trim()).filter(Boolean);
  const ptime = txt('#publish_time') || meta('article:published_time')
                || metaTexts.find(dateish) || '';
  return {
    title, publish_text: ptime,
    account: txt('#js_name') || txt('.profile_nickname'),
    author: txt('#js_author_name') || metaTexts.find(t => t && !dateish(t)) || '',
    biz: p.get('__biz'), mid: p.get('mid'), idx: p.get('idx'),
    href: location.href,
    ct: (typeof ct !== 'undefined' ? String(ct) : ''),
    chars: document.body ? document.body.innerText.length : 0,
    scroll_h: document.body ? document.body.scrollHeight : 0,
    view_h: window.innerHeight
  };
})()
```

四个要点：

1. **选择器要给多个备选**：微信改版会换 id/class，`#activity-name` 不行就试 `h1.rich_media_title`、`og:title`。
2. **`ct` 是页面里的全局变量**，值是精确的发布时间戳（10 位），比 OCR 出来的「昨天」靠谱得多。
   拿不到时才退回解析文本时间（`parse_publish`）；**两种时间都没有 `valid()` 就判失败，不入库**。
3. **正文是异步渲染的**：刚点开时 DOM 可能只有骨架、`title` 为空，`og:title` 会先出来。
   所以取数按 0.7~1 秒轮询、最多 6 秒，直到「标题 + 时间 + mid」都齐。
4. **作者和时间共用一个 class**：JS 侧按日期样式挑时间，手机端 `extract()` 再用 `DATE_RE`
   兜一层，不像日期的直接丢弃。`account` 字段用于防串号校验，`scroll_h/view_h` 给拟人阅读算滚动距离。

### 8.7 URL 清理

文章 URL 里带一堆跟会话绑定的参数（`sessionid`、`pass_ticket`、`exportkey`、`key`），
存下来过几天就失效。只保留稳定的五个：

```python
keep = ("__biz", "mid", "idx", "sn", "chksm")
```

### 8.8 判断「新开的是哪一篇」

点卡片后要等页面加载。一开始用 devtools 的 target id 判断「有没有新页面」，
结果微信会复用同一个 target，只能等满 20 秒超时。改成比较 URL：

```python
before = {p["url"] for p in pages(dev)}   # 点之前记下现有文章页 URL
v.tap_item(card)
page = wait_article_page(dev, before=before)   # 只认「URL 变了」的页面
```

单篇耗时从 26 秒回到 8 秒。
---

## 9. 水位线：整个系统最核心的 20 行

### 9.1 要解决的问题

每天抓一次，列表里大部分是已经抓过的旧文。需要回答两个问题：

1. **哪些是新的？**（决定存不存、要不要读）
2. **什么时候可以停？**（不能每次都把整个历史翻一遍）

### 9.2 三种方案，只有一种能用

| 方案 | 能不能判新 | 能不能停 | 问题 |
|---|---|---|---|
| 按发布时间 | 勉强 | 能 | 列表里的时间是「昨天」「10月25日」这种文本，精度只到天；时区/跨年/相对时间都要自己算，错一次就漏一天 |
| 按 URL 去重 | 能 | **不能** | 只能知道「这篇存过」，但不知道「该不该继续往下翻」，每次都要翻到底 |
| **(mid, idx) 水位线** | 能 | 能 | 需要拿到 mid/idx（点开文章后 CDP 里就有） |

关键洞察：**公众号列表严格按时间倒序**，而 `mid` 是微信的消息序号，同一号内随发布单调递增。
所以列表里的 mid 是从大到小排的 —— 一旦遇到 mid 比水位线小的，后面全部更旧，可以直接停。

### 9.3 mid 和 idx 分别是什么

点开任意一篇公众号文章，URL 里都有：

```
https://mp.weixin.qq.com/s?__biz=MzkzODYxNzU5Mw==&mid=2247516038&idx=1&sn=...
                                ↑ 公众号ID            ↑ 消息ID      ↑ 组内序号
```

- `mid`（message id）：**一次群发**对应一个 mid。同一次群发里如果有 3 篇图文，3 篇的 mid 完全一样。
- `idx`（index）：这次群发里的第几篇，从 1 开始。

所以 `mid` 单独用不够（一次群发多篇会互相覆盖），必须 `(mid, idx)` 组合。

### 9.4 水位线的定义

```python
# accounts 表里每号两个字段
max_mid  INTEGER DEFAULT 0
max_idx  INTEGER DEFAULT 0

# 数据库里存的是「上一次完整扫描确认到的最新位置」
# 但每一轮开始时读出来作为 base，本轮不修改它
watermark = (max_mid, max_idx)   # 本轮 base
```

注意：**它不是"已经保存的最大值"，而是"本轮可以安全停止的边界"**。
如果本轮因为上限/超时/页面异常没扫完，数据库里的水位线必须保持不变，
否则下一轮会把还没扫到的旧群发当成"边界外"永久跳过。

比较用 Python 的元组比较（就是字典序：先比 mid，mid 相等再比 idx）：

```python
(2654704295, 3) > (2654704295, 1)   # True   同一次群发的第 3 篇更新
(2654704295, 1) > (2654704241, 9)   # True   后一次群发永远更新，idx 大小无关
```

### 9.5 判定表（历史版本；当前手机端见 ARCHITECTURE 14.3）

> 下面 A/B/C/D 是旧的水位线方案，用于理解问题来源；手机端 2026-12-01 起已改为按 mid 分组，
> 不再以“连续 N 篇更早”或当天日期作为边界。

设本轮开始时的水位线（base）为 `(bm, bi)`，刚点开的文章是 `(mid, idx)`：

| 情况 | 条件 | 含义 | 动作 |
|---|---|---|---|
| A | `mid > bm` | 更晚的一次群发 | **候选新文**：尝试入库、记录本轮最大值、拟人阅读 |
| B | `mid == bm and idx > bi` | 同一次群发里还没抓的兄弟篇 | **候选新文**：同上 |
| C | `mid == bm and idx <= bi` | 同一次群发里已经抓过的 | 跳过，**继续往下看**（可能还有 B） |
| D | `mid < bm` | 更早的一次群发 | 边界：先确认一次，连续 2 篇才**本轮结束** |

关键区别：A/B 只是"本轮候选"，**本轮内不要改数据库里的水位线**。
只有真正走到 D（或首抓走完当天）时，才把数据库水位线落到本轮扫描到的最大值。
这样即使中途被 max_n、超时、返回失败打断，下一轮仍然从旧 base 重新扫，
不会漏掉 base 和最新之间还没抓的文章。

注意 C 的存在：不能因为第一篇是旧的就把整组跳过 —— 一次群发可能有 5 篇，
上次只抓到第 3 篇，这次要能补上第 4、5 篇。

### 9.6 主循环（完整伪代码）

> 以下状态机以**手机端** `mobile/engine.py` 为准；服务器版 `werss/run.py` 仍是旧实现，尚未迁移。

```python
base_mid, base_idx = store.watermark(slug)   # 本轮固定的起点，不随扫描变化
first_run = (base_mid, base_idx) == (0, 0)
skip_known = False                            # 默认严格模式；true 才按标题跳过
known = load_known_titles(store, slug) if skip_known else {}
scan_max = None          # 只由点开确认过的文章推进（严格模式）
completed = False        # 是否真的走到了边界/当天末尾
unresolved = False       # 有文章身份没确认：即使 completed 也要撤销
seen_key = set(); tried_cards = []      # (屏幕摘要, 纵向位置)
recent_open = []                        # (位置, 最近打开文章的归一化标题)，最多 3 条
blocked_titles = set()                  # 确认重复的卡片标题：当前屏不点，滚动/展开后清空
old_skips = 0; miss = 0; blank = 0
page_fails = 0; pages_ok = 0   # 连续拿不到页面 / 本轮拿到过页面：用于通道熔断

# 前置：导航到公众号主页 -> 检测截图指纹滚到顶 -> 校验标题栏确实是这个号
while not completed:                           # 一次扫到边界/当天末尾；只有超时/异常才结束
    if time.time() >= deadline: timed_out = True; break
    if time.time() >= deadline: timed_out = True; break

    items = v.read()
    if 有「余下 N 篇」且不是刚点过的:  v.tap_item(more); continue   # 先展开群发

    cards = profiles.parse(items, w, h)
    cards = 排掉 tried_cards (屏幕摘要+位置) / blocked_titles 和左侧头像
    for c in cards:                            # 严格模式不按标题跳过，全部点开确认
        hit = match_known(c.title, known) if skip_known else None
        if hit: scan_max = max(scan_max, hit); old_skips += 1
        else:   fresh.append(c)
    if old_skips >= 6: completed = True; break
    # 最近打开文章的标题片段只排序：先点正常候选，没有正常候选才点疑似重复
    normal = [c for c in fresh if not _recent_title(recent_open, c.title)]
    suspect = [c for c in fresh if _recent_title(recent_open, c.title)]
    cands = normal or suspect

    if not cands:                              # 空屏/整屏大图
        blocked_titles.clear()                 # 滚动后是新内容，解除当前屏屏蔽
        v.scroll_list(h); blank += 1           # 严格模式只小步翻，不做 70~80% 大跳
        if 翻后逐像素摘要和翻前一样: completed = True; break    # 列表到底了
        continue
    blank = 0

    card = cands[0]; tried_cards.append((screen_sig, card.y))
    before = page_urls(dev)
    v.tap_item(card)
    page = wait_article_page(dev, before=before, deadline=deadline)
    if not page:
        unresolved = True; page_fails += 1; back()
        # 一张都打不开 = 调试通道坏了，别把预算全耗在 20 秒超时上
        if page_fails >= 3 and pages_ok == 0:
            return error("WebView 调试通道不可用（先打开 debugxweb.qq.com/?inspector=true）")
        continue
    pages_ok += 1; page_fails = 0

    # 页面是分阶段渲染的：标题先出、时间后出。轮询到三者齐全，最多 6 秒
    data = None
    until = time.time() + 6.0
    while True:
        data = extract(dev, page)
        if valid(data, name): break             # mid/idx/biz/url/标题/时间/账号
        if time.time() >= until: break
        sleep(0.7 ~ 1.0)
    if not valid(data, name):
        unresolved = True                      # 日志会写明缺的是"时间/标题/biz"
        if not back(): break
        continue

    _rt = _tkey(data.title)
    if _rt:
        recent_open.append((card.y, _rt)); del recent_open[:-3]

    key = (data.mid, data.idx)
    if key in seen_key:
        blocked_titles.add(_tkey(card.title))   # 当前屏不再点这张卡；滚动/展开时清空
        if not back(): break
        continue
    seen_key.add(key)

    if first_run:                              # 首抓只认今天
        d = pub_date(data.publish_ts)
        if d is None: unresolved = True; back(); continue
        if d != today:
            if not back(): break
            miss += 1
            # 有新增时 2 篇不是今天即停；本轮还没有新增时放宽到 6 篇（防多篇置顶旧文）
            if new > 0 and miss >= 2: completed = True; break
            if new == 0 and miss >= 6: completed = True; break
            continue
        fresh = True
    elif data.mid < base_mid:                  # 边界 (见 9.8)
        if not back(): break
        miss += 1
        if new > 0 and miss >= 2: completed = True; break
        if new == 0 and miss >= 6: completed = True; break
        scroll_back(); continue
    else:
        miss = 0
        fresh = data.mid > base_mid or (data.mid == base_mid and data.idx > base_idx)

    if fresh:
        inserted = store.save(data)
        scan_max = max(scan_max, key) if scan_max else key
        if inserted: old_skips = 0; read_article(...)   # 真新文才拟人阅读
        else:        old_skips += 1; store.refresh_meta(data)  # 库里已有，顺手补时间
    else:
        old_skips += 1; store.refresh_meta(data)
    if old_skips >= 6: completed = True; break
    if not back(): break                       # 回不到主页：本轮不落水位线

# 收尾
if not completed and new == 0 and opened >= 6 and not unresolved:
    completed = True          # 扫了一堆却一篇新的都没有：别再每半小时补跑
if completed and unresolved:
    completed = False         # 有身份没确认的文章，整轮不落水位线
if completed and scan_max is not None:
    store.set_watermark(slug, *max((base_mid, base_idx), scan_max))
# 未完成：保持 base，hit_limit=1
# web 层再分流：有新增、或通道正常但未扫完 -> 20~50 分钟补跑；
# 只有 page_fails>0 且 pages_ok==0（一张文章页都打不开）才按失败退避
```

### 9.7 首抓：只收当天（重要设计选择）

新号的 `watermark == (0, 0)`，此时 `mid < base_mid` 永远不成立 —— 如果照常跑，
它会把几个月的历史一篇篇抓回来（差评这种有 7000+ 篇原创的号，能抓一整周）。

所以首抓单独一套规则：

1. 只收**今天**发布的文章（`publish_ts` 转东八区日期 == 今天）
2. 当天可能有多次群发、每次多篇 → 全都收
3. **有新增时连续 2 篇不是今天**就停；**本轮还没有新增时放宽到 6 篇**（防多篇置顶旧文挡在前面）
4. **首抓期间不推进水位线**，只有「走完一整天」（确认到达边界）才落
5. 日期取不到时**不能当成今天**：跳过这篇、保持水位线不动，下一轮重试

第 4 点是关键。如果边抓边推水位线，抓到第 6 篇（上限）就停了，
剩下的当天文章 mid 更小，下一轮会被判定成「早于水位线」永远抓不到。
同理，如果中途被 `back_to_profile` 失败、连续空屏或超时打断，也不能落水位线。

```python
if first_run:
    scan_max = max(scan_max, key) if scan_max else key    # 先攒着
else:
    scan_max = max(scan_max, key) if scan_max else key    # 常规也先攒着

# 循环结束后
if completed and scan_max is not None:
    store.set_watermark(slug, *max((base_mid, base_idx), scan_max))
elif first_run:
    pass   # 今天没有新文章：保持 (0,0)，下次继续只看当天
# completed=False：保持旧 base，下一轮重扫
```

### 9.8 边界为什么要多确认几篇

`mid < base_mid` 就停，理论上没问题。但实际有两个例外：

1. **置顶/作者精选**：如果 OCR 没认出「作者精选」这四个字，置顶的旧文章会被当成时间线卡片，
   它的 mid 一定很小 → 立刻停止 → 当天的新文全漏。
2. **一次群发没展开干净**：如果「余下 N 篇」没被 OCR 认出，我们会滑到下一组（更早），
   然后停止 —— 被折叠的那几篇就永久丢了（水位线已经越过它们）。

所以边界改成「**有新增时连续 2 篇**都更早才停；**本轮还没有新增时放宽到 6 篇**」，
并且第一次遇到时先往上滑一点，确认边界那一组有没有残留的「余下 N 篇」：

```python
elif data.mid < base_mid:
    if not back_to_profile(deadline=deadline):
        break                     # 返回失败：completed 保持 False，不落水位线
    miss += 1
    if new > 0 and miss >= 2:
        log("连续 2 篇都更早，停止")
        completed = True
        break
    if new == 0 and miss >= 6:
        log("连续 6 篇都更早且没有新增，按完成处理")
        completed = True
        break
    log("早于水位线，继续确认（本轮新增 {new} 篇）")
    scroll_back(dev, w, h)      # 往上回一点，下一轮会重新检查「余下 N 篇」
    continue
```

首抓同样：本轮还没收到当天的文章时，不能因为前两篇是置顶旧文就停；放宽到 6 篇。
6 篇是启发式上限——再多置顶旧文的号会漏，但实测常见账号最多 1~2 篇置顶。

代价是「没有新文章」的轮次会多打开最多 6 篇旧的（约 1 分钟），换来的是不会漏当天。

### 9.9 guid 与幂等

每篇文章的全局唯一键：

```python
guid = f"{slug}:{biz}:{mid}:{idx}"
#            ↑ 必须带 slug！
```

为什么必须带 slug：换号失败时，上一次打开的还是上一个号的文章，
如果 guid 只有 biz/mid/idx，就会把 A 号的文章记到 B 号名下，静默丢数据。

入库用 `INSERT OR IGNORE`，重复抓同一篇是无害的（返回 False 表示没插入）。
这让整个系统天然幂等：任何一步失败重跑，最多重复打开文章，不会产生脏数据。

### 9.10 常见错误对照

| 现象 | 原因 |
|---|---|
| 同一次群发的第 2、3 篇永远抓不到 | 去重/判定只用了 mid |
| 抓到昨天的之后又打开了前天的 | 停止条件是「连续 N 篇旧」，而不是 mid 边界 |
| 首抓把几年历史翻出来了 | 水位线 (0,0) 时 `mid < base_mid` 永不成立 |
| 首抓抓到一半，剩下的永远不抓 | 首抓期间推进了水位线 |
| 群发最后几篇消失 | 没点「余下 N 篇」 |
| 文章页没加载完就被判定「已过水位线」 | 历史上没校验 mid/标题，mid=0 < 水位线；现在已被 `valid()` + 6 秒轮询拦住（见 8.6 / 9.6） |
| 库里缺时间的文章一直被标题跳过 | 仅在 `skip_known_titles=true` 时生效；标题命中就跳过，没检查库里那条有没有时间。现在 `match_known` 遇到 `has_ts=False` 会放行去补时间 |
| 同一屏的标题碎片被反复点开 | 去重键含每轮都变的屏幕指纹；现在改用 `tried_cards (屏幕摘要, 纵向位置)`，重复点开由 `seen_key (mid,idx)` 兜底 |
---

## 10. 拟人化：让节奏不像脚本

目标不是「骗过风控」，而是**不要制造明显的机器特征**：固定间隔、固定步长、匀速滑动。

> 本章参数以手机端 `mobile/vision_local.py` / `mobile/engine.py` 为准。服务器版 `werss/vision.py`
> 用重尾混合分布（列表 60/28/12%、正文 55/35/10% 三档），还有走神/回看，参数在 `werss/config.py` 里可配。

### 10.1 阅读深度

每篇新文章随机抽一个阅读深度：

```python
r = random.random()
depth = 1.0 if r < 0.50 else                            # 50% 读完
        random.uniform(0.45, 0.85) if r < 0.80 else     # 30% 读一半
        random.uniform(0.10, 0.32)                      # 20% 只扫开头
```

服务器版里，读完的那 50% 会在结尾强制滚动到最底部（分 3 次补），然后再停留 0.6~1.4 秒就退出；（手机端没有这段，最后只停 0.3~0.9 秒）
不会在尾部杵很久。

### 10.2 停顿时长由内容量反推

不要写 `sleep(2)`。先拿到这篇文章的字数和可滚动高度，再算：

```python
chars_per_px = chars / total_phys              # 每滚动 1 像素对应多少字
read_s = d * chars_per_px * sec_per_char * random.uniform(0.7, 1.3)
#        ↑ 这一屏滚了多远              ↑ 每秒读多少字，每篇略有快慢
time.sleep(max(0.2, min(read_s, 4.5)))
```

`pace` 取 0.02（每秒 50 字的上限），实际停下来多久还被两件事压住：**单屏最多停 4.5 秒**、
**整篇最多 min(60, max(8, 字数 × 0.02 × 1.2)) 秒**。所以长文不会读出十几分钟，短文也不会一闪而过。

### 10.3 随机化清单

| 行为 | 随机范围 |
|---|---|
| 列表滚动距离 | 0.10~0.28 屏 |
| 列表滚动时长 | 700~1200ms |
| 正文滚动距离 | 0.35~0.65 屏 |
| 正文滚动时长 | 280~520ms |
| 点击位置抖动 | 高斯 σ=5px，限幅 ±10px |
| 走神（多停一会） | 5% 概率 +1~4 秒 |
| 回看（往回划） | 8% 概率，回 0.12~0.28 屏 |
| 每篇文章的阅读速度 | ×0.8~1.25 |

### 10.4 时间预算

- 无新文章：约 30 秒~2 分钟（标题命中库内会跳过；边界处最多点开 6 篇，不阅读）
- 1 篇新文：约 2.5 分钟
- 3 篇新文：约 4 分钟
- 单篇阅读上限：`min(60, max(8, 字数 × pace × 1.2))` 秒
- 单号硬上限：12 分钟（`run_timeout_min`，仅手机端），deadline 已贯穿导航/取数/阅读，超时就收工并补跑

---

## 11. 存储与 RSS

### 11.1 表结构

```sql
CREATE TABLE accounts (
    slug       TEXT PRIMARY KEY,     -- 英文短名，用于文件名 /feed/<slug>.xml
    name       TEXT NOT NULL,        -- 微信里的显示名
    max_mid    INTEGER DEFAULT 0,    -- 水位线
    max_idx    INTEGER DEFAULT 0,
    last_run   TEXT,
    next_due   TEXT,                 -- 下次计划时间（ISO 字符串，带时区）
    last_result TEXT                 -- 最近一次结果摘要
);

CREATE TABLE articles (
    guid        TEXT PRIMARY KEY,    -- slug:biz:mid:idx
    slug        TEXT NOT NULL,
    title       TEXT NOT NULL,
    url         TEXT NOT NULL,
    publish_ts  INTEGER,             -- 秒级时间戳
    publish_text TEXT,               -- 页面上的原文时间，做兜底显示
    author      TEXT,
    mid         INTEGER,
    idx         INTEGER,
    biz         TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX idx_articles_slug_ts ON articles(slug, publish_ts DESC);
```

**库是唯一真源，rss.xml 每次由库重建**。这样即使某次抓取失败，feed 也不会变空或重复。

### 11.2 RSS 生成

```python
<rss version="2.0"><channel>
  <title>越女事务所</title>
  <link>https://mp.weixin.qq.com/</link>
  <lastBuildDate>Sun, 26 Oct 2026 23:34:04 +0800</lastBuildDate>
  <item>
    <title>买到了诱人国债，2.2%超安心</title>
    <link>https://mp.weixin.qq.com/s?__biz=...&mid=2247516038&idx=1&sn=...</link>
    <guid isPermaLink="false">yuenv:MzkzODYxNzU5Mw==:2247516038:1</guid>
    <pubDate>Sun, 26 Oct 2026 18:03:00 +0800</pubDate>
  </item>
</channel></rss>
```

两个细节：

- `pubDate` 必须是 RFC 822 格式（`%a, %d %b %Y %H:%M:%S +0800`），阅读器才认。
- 写文件用「临时文件 + `os.replace`」，避免阅读器正好读到半个文件。

---

## 12. 调度与服务化

### 12.1 调度不是 cron

cron 是固定时刻，一眼就能看出是机器。这里的规则：

```python
seed = md5(f"{slug}|{日期}|{时段}")     # 每个号每个时段一个固定种子
rng  = Random(seed)
when = 计划时间 + rng.uniform(-90, 90) 分钟
# 不再按天跳过
```

用「固定种子」而不是纯随机，是为了**可复现**：同一天重启程序，排期不会变。

用 `next_due` 字段代替「几点几分执行」：每次跑完写入下一次的时间，
调度器每分钟扫一遍「谁到期了」，逻辑简单，重启也不丢状态。

补充规则：

- 错过超过 6 小时就顺延到明天（避免开机瞬间连跑好几个号）
- 抓满上限**且本轮有新增**（还有新文章）→ 20~50 分钟后自动补跑一轮
- 未扫完但**0 新增**（通道坏了/卡在同一篇）→ 不补跑，走失败退避，避免无限空转
- 失败 → 30 分钟后再试；连续 3 次失败 → 顺延到明天并在界面上标红

### 12.2 任务队列

只有**一个** worker 线程。因为手机屏幕只有一个，两个任务同时跑必然打架。

```python
QUEUE = queue.Queue()
def worker_loop():
    while True:
        job = QUEUE.get()
        try:     run(job)
        except Exception as e:  job.state = "失败"; job.summary = str(e)
        finally: persist(job); QUEUE.task_done()
```

### 12.3 Web 服务

`http.server.ThreadingHTTPServer` 就够了，不用 Flask。要点：

- 静态页：`GET /` 返回 `ui.html`
- 状态：`GET /api/state`（号列表、下次时间、当前任务、上次结果）
- 动作：`POST /api/run`（立刻抓）、`POST /api/test`（只取不存）
- 任务：`GET /api/job?id=`（排队/运行中/日志）
- 记录：`GET /api/runs`、`GET /api/runs?id=`、`GET /api/articles?slug=`、`GET /api/log`
- 输出：`GET /feed/<slug>.xml`（落到 `feed/<slug>/rss.xml`）
- 通道异常：`GET /api/state` 的 `alert` 字段 + Web UI 顶部红色横幅；调试通道失效时振动/白灯提醒
- **权限**：非本机 IP 只允许 `/feed/`；管理接口还校验 Host/Origin，挡住本机网页的 CSRF/DNS rebinding

号与号之间还会插入 25~90 秒间隔；服务器版由 systemd timer 每 10 分钟 tick 一次。

### 12.4 GitHub 自动发布（手机端）

每次成功抓取写完 `feed/<slug>/rss.xml` 后，`mobile/publish.py` 会把它映射成
`<公众号名>.xml`，同步到手机上的 `~/wxrss` 克隆并推送：

```python
git pull --rebase --autostash          # 先同步远端其他源的更新
if 去掉 lastBuildDate 后内容相同: return  # 没有新文章就不产生提交
cp feed/<slug>/rss.xml ~/wxrss/<公众号名>.xml
git add <公众号名>.xml
git commit -m "update rss: <公众号名>"
git push origin main
```

- 发布失败只写日志，不影响抓取；本地提交保留，下一轮 pull 后一起推。
- `config.json` 的 `publish_enabled`（默认 true）可以关闭。
- 手机环境：git 从 Termux deb 解包安装；SSH 复用本机 key，`core.sshCommand` 用
  `env -u LD_LIBRARY_PATH /system/bin/ssh -F ~/.ssh/config` 走 `ssh.github.com:443`。

---

## 13. 从零实现的推荐顺序

别一上来写调度。按下面七步走，每步都能独立验证。

| 里程碑 | 做什么 | 验收标准 |
|---|---|---|
| M1 | 设备层：`su -c screencap` + PIL 存图 | 能把手机当前屏幕存成本地 png，肉眼可见 |
| M2 | OCR：det+rec 跑通 | 给自己截一张微信首页，能读出「微信/通讯录/发现/我」 |
| M3 | 视觉+导航：回首页 → 通讯录 → 公众号 → 列表页 | 能稳定进入 BrandServiceIndexUI（多试 5 次都成功） |
| M4 | 索引跳转 + 进主页 | 输入号名，能进到 ContactInfoUI，标题栏名字对得上 |
| M5 | 卡片解析 + 点开 + CDP 取数 | 能连续打开 3 篇文章，打印出 title / 时间 / url（CLI 不打印 mid/idx，它们在日志里） |
| M6 | 分组状态机 + 入库 + RSS | 首抓完整 3 组、日常到 prefix/floor/到底、组不完整不前进、重复跑不重复入库。`tests/test_watermark.py` 覆盖 9 个组状态用例；提醒/视觉用例另计。 |
| M7 | 调度 + Web UI + 开机自启 | 手机关屏放一晚，第二天有新文自动入库，feed 可订阅 |

每一步失败时**先看截图**：把当前屏幕存下来，人眼判断「现在到底在哪个页面」，
比盯着日志猜快十倍。

---

## 14. 排障手册

| 现象 | 先查什么 | 常见原因 |
|---|---|---|
| 识别出来全是乱码 | 打印 `chars[:10]` 和 `chars[k]` | 字表错位（少补一个 blank） |
| 点哪里都没反应 | `dumpsys activity activities \| grep mResumedActivity` | 微信不在前台；或点在系统导航栏上 |
| 进了群聊/别的页面 | 看导航每一步的 activity | 坐标硬编码失效，改 OCR 定位 |
| 一直等不到文章页 | `/proc/net/unix \| grep devtools`；微信 socket 的 `/json/version` | inspector 没开（`Chrome/100` 且 `/json/list=[]`）/ xweb 进程换了 / socket 没重扫。连续 3 次拿不到页面代码会直接报错，不再空转；Web UI 顶部会出红色横幅并振动/闪灯 |
| 文章页拿到了但 mid=0 | 打印 `location.href` | 页面还没渲染完，要轮询标题+时间 |
| 抓到的文章没时间（RSS 无 pubDate） | 看日志里「新增 · -」和取数轮询日志 | 页面只出标题没出 `ct`/`#publish_time`；现在 `valid()` 会拦、轮询 6 秒，仍不行就不入库 |
| 同一卡片被连点几次 | 看「候选」里的标题是否只差一两个字 | OCR 形近字抖动；`tried_cards (屏幕摘要, 纵向位置)` + `seen_key (mid,idx)` 去重 |
| 每次只抓到 1 篇 | 看日志里「余下 N 篇」有没有出现 | 没展开群发 |
| 抓到旧文还在读 | 看「已收录」后是否还调用阅读 | 新旧判断和阅读逻辑耦合了 |
| 重启后服务没起来 | `logcat \| grep termux` | 自启脚本里 `su` 在开机早期不返回 |
| GitHub 发布失败 | `~/web.log` 搜「发布」；`cd ~/wxrss && git status` | SSH key/443 配置失效、远端有新提交未 rebase、或 git 被 Termux 包升级覆盖；手动 `git pull --rebase --autostash && git push origin main` |
| 局域网 404 | `curl -I http://127.0.0.1:8765/feed/x.xml` | 路径正则、或者 feed 还没生成 |

---

## 15. 参数表（可以直接抄）

| 参数 | 值 | 说明 |
|---|---|---|
| det 输入短边 | 736 | 再大更准但更慢 |
| 检测二值化阈值 | 0.3 | 偏低，宁可多框 |
| 框平均置信度阈值 | 0.5 | 过滤纯噪声 |
| unclip 系数 | 1.6 | 外扩，防首尾笔画被裁 |
| rec 输入高 | 48 | 模型固定 |
| rec 最大宽 | 320 | 超长文本会被压缩 |
| OCR 线程 | 4 | arm64 手机上最优 |
| 首抓上限 | 6 篇 | 一天多次群发也够 |
| 单号时长上限 | 12 分钟 | `run_timeout_min` |
| 调度抖动 | ±90 分钟 | `jitter_min` |
| 跳过概率 | 0（已移除） | 兼容旧配置，不再生效 |
| 补跑 | 不再按篇数 | 一次扫到边界/当天末尾；只有超时/异常才重试 |
| 无进展退避 | 30 分钟，3 次后顺延 | 只有 `page_fails>0 且 pages_ok==0`（一张文章页都打不开），或任务抛错 |
| 按标题跳过 | `false`（严格模式） | `skip_known_titles`；true 才启用旧的标题匹配跳过，更快但可能漏 |
| 自动发布 | `true` | `publish_enabled`；每次写完 feed 同步到 `~/wxrss` 并 push |

### 15.1 本机实测与已做优化（2026-11-29）

| 操作 | 耗时 |
|---|---|
| 全屏 OCR（lite） | 4.2s |
| 裁掉顶/底再 OCR | 3.9s（检测固定缩到短边 736，裁图省不了） |
| `screencap -p` | 1.17s |
| `screencap` raw | 0.30~0.41s |
| `su -c true` | 52ms |
| `dumpsys activity` | 74ms |
| `wm size` | 96ms |

已做：手机端 raw 截图（失败回退 PNG）、整屏 OCR 按**逐像素摘要**缓存（不是 768-bit 二值指纹）、
屏幕尺寸缓存、卡片去重改 `(屏幕摘要, 纵向位置)`、已收录屏不再当空屏大跳、主页两次 BACK 回列表、
CDP socket 列表缓存 + `/json` 超时 1.2s、`read_article` 复用 extract 的统计。
稳定性：默认严格模式（不按标题跳过）、边界在“本轮无新增”时放宽到 6 篇、首抓同样。
发布：`feed/<slug>/rss.xml` → `<公众号名>.xml` → `~/wxrss` pull/commit/push；无变化不提交；
失败只写日志，不影响抓取（见 12.4）。
实测同一组 2 篇：113.0s → 95.0s（速度参考）；严格模式会多开边界旧文，速度不再是优先项。
回归测试 28 个。

未做：常驻 root shell（约 5~10s/轮，风险高）、积压时压缩拟人阅读（最大剩余项，
新文 6~60s/篇）、单页复用 CDP WebSocket、初始列表 OCR 后用固定索引坐标直接跳字母（省一次 4.2s OCR）、
`det_side` 调优、解析日期头后按日期严格早于水位线来跳过（比 6 篇启发式更硬）。

---

## 16. 文件地图

```
werss/                      通用（服务器 / 手机共用）
  discover.py               导航：回首页、通讯录、公众号列表、索引跳转、进主页
  profiles.py               主页卡片解析（日期分区 / META 确认 / 多行标题）
  article.py                CDP 取数脚本、URL 清理、时间解析、拟人阅读（服务器版）
  store.py                  SQLite：账号 / 文章 / 水位线 / 调度字段
  rss.py                    RSS 2.0 生成 + 原子替换
  ocr_lite.py               numpy + onnxruntime 的 OCR（手机端用）
  ocr.py                    OCR 后端切换（rapid / lite）

mobile/                     手机端专有
  device.py                 su -c 截图 / 点击 / 滑动 / 唤醒 / 前台 activity
  vision_local.py           截图 + OCR + 点击（接口和服务器版 Vision 对齐）
  cdp_local.py              抽象 socket 连接 + HTTP over unix + 最小 WebSocket
  engine.py                 单号抓取引擎（水位线、边界、阅读、超时）
  web.py                    HTTP 服务 + 任务队列 + 调度 + 抓取记录
  publish.py                把 feed XML 同步到 ~/wxrss 并 push GitHub
  ui.html                   移动端界面（单文件，无框架）
  cli.py                    命令行入口（doctor / test / run）

scripts/
  deploy_mobile.sh          推送手机端代码并重启服务
  phone_bootstrap.sh        手机一次性准备（动画、Doze、adb 端口）
  fix_missing_time.py       检查/清理历史缺发布时间的行（默认只报告，--delete 才删）

tests/
  test_watermark.py         水位线/首抓/中断/严格模式/置顶旧文/取数校验等回归测试（共 28 个用例，python -m unittest discover -s tests）
```

---

## 17. 最后：三个「反直觉」的经验

1. **别信 activity 名**。微信 8.0.6x 里首页和聊天页都叫 LauncherUI，判断页面状态要靠界面特征（底部 tab 栏）。
2. **别用固定坐标**。同一个手机换个导航栏配置，0.96h 就从「发现」变成系统返回键。
   能用 OCR 找到文字就点文字，找不到才退回坐标，并且点完必须校验。
3. **判断要基于数据，不要基于时间**。「这篇比上次新吗」只有 `(mid, idx)` 答得准，
   任何基于日期文本、URL 字符串、页面位置的判断都会在某个边界翻车。
