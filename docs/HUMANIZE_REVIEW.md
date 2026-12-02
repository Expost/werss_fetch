# 拟人逻辑 Review（待决定）

- 日期：2026-12-02
- 状态：**仅记录，未修改代码**
- 背景：测试/立即抓取时，已入库文章打开后返回过快；进一步 review 了手机端阅读、滚动、导航的全部拟人逻辑。

## 结论

手机端不是最近被改坏的。完整拟人模型从 Git 初始导入起就只在服务器版
（`backup/server/werss/vision.py`、`backup/server/werss/article.py`）里；
手机版（`backup/phone/mobile/vision_local.py`、`engine.py`）一直是精简实现。

用户记忆中的“旧文也翻一下、重尾滚动、走神/回翻”来自服务器版代码和
`docs/ARCHITECTURE.md` 第 5.7 节，不是手机端曾经有过后来被删掉。

Git 证据：

```bash
git log --all --oneline -S"pace = 0.02"                 # 只有 c499980
git log --all --oneline -S"库里已有，跳过阅读"           # 只有 c499980
git log --all --oneline -S"random.uniform(0.35, 0.65)"  # 只有 c499980
git log --all --oneline -S"mood=0.6"                    # 只有 c499980
```

- `c499980 Initial import`：同时导入服务器版和手机 Termux 版，手机版当时就是精简版。
- `60ba194 feat: add root single-APK packaging`：`vision_local.py` 只改了 `WERSS_HOME` 路径。
- `6222046 reorg`：只把 `mobile/` 重命名到 `backup/phone/mobile/`（similarity 100%）。
- `568fdec` / `d084cc1` 等分组、APK 提交没有改 `read_article` / `scroll_read`。

## 当前实际行为

### 旧文

- `run_account` 的已入库分支现在会调用 `skim_article()`：
  - 有滚动内容：翻 1~2 下，每下 10~22% 屏，停 0.45~1.1s。
  - 短文章：只停 0.9~1.8s。
- 真机日志：`库里已有，翻一下再返回` / `旧文翻看 1.6s`（2026-12-02 L先生说）。
- 结论：已不再秒退，但 1.6s 仍偏短；是否加长等真机测试后决定。

### 新文阅读

`engine.py::read_article` 当前模型：

```python
pace = 0.02 * mood
end = time.time() + min(60.0, max(8.0, chars * pace * 1.2))
sleep = d / total_phys * chars * pace * random.uniform(0.7, 1.3)
time.sleep(max(0.2, min(sleep, 4.5)))
```

问题：

1. `pace=0.02` 是 50 字/秒；服务器版 `dwell_per_char` 默认 0.04，约 25 字/秒。
2. 每次停留最多 4.5s，长文实际总时长经常只有 15~35s，达不到 `end` 期望。
3. 缺少服务器版已有的：
   - 每篇阅读速度 ×0.8~1.25 随机
   - 5% 走神 +1~4s
   - 8% 往回翻一点
   - 读到底用 CDP `scrollY` 校正，最多补 3 下
   - 结尾 0.6~1.4s 的“看完停留”
4. `depth` 分布仍是 50% 到底 / 30% 一半 / 20% 扫开头，但“到底”经常只是滑到底，不是按阅读时间读完。

### 正文手势

`vision_local.py::scroll_read`：

```python
dist = h * random.uniform(0.35, 0.65)  # 756~1404px（1080x2160）
duration = random.randint(280, 520)    # 1.5k~5k px/s
```

问题：

- 距离和时长都是均匀分布，缺少重尾。
- 服务器版 `vision.py::_gesture` 是 35~65% / 65~95% / 95~120% 混合分布，
  速度对数正态（基准 1500px/s），偶尔 ×1.6~2.6 甩一下。
- 现在每步都是大步快滑，节奏偏机械。

### 测试模式

`latest()`：

- 固定 `read_article(..., mood=0.6)`，比正式抓取再快 40%。
- 空屏 >=2 时仍有一次 46~66% 屏的大跳（`engine.py:713-716`），
  与正式抓取“只小步翻”的策略不一致，可能跳卡。
- 测试模式不查库，所以“库里已有”行为只出现在正式 `run_account`。

### 列表滚动和导航

- `vision_local.py::scroll_list`：距离固定 10~28%，停顿均匀 0.4~2.2s；
  服务器版有 10% 几乎不停、12% 停 3~8s 的重尾停顿。
- `discover.py` 多处固定等待/固定坐标：
  - `open_subscription_list`：1.5s / 2.2s
  - `find_and_open`：2.0s / 2.2s，右上角固定 `(0.935w, 0.065h)`
  - `jump_by_index`：固定 x=0.972w、固定等 1.8s
  - `scroll_to_top`：60% 屏、280~450ms，连续最多 8 次
- 不影响抓取正确性，但多次运行时节奏会很一致。

## 可选修法（未实施）

按优先级：

1. 恢复正文 `scroll_read` 重尾手势模型（距离混合分布 + 速度对数正态）。
2. 恢复阅读时间模型：`dwell_per_char=0.04`、每篇速度抖动、走神、回翻、到底校正。
3. 测试模式去掉 `mood=0.6`，并去掉测试路径的大跳屏。
4. `skim_article()` 从 1.6s 提到 2.5~4s（先停 0.3~0.8s，翻 2~3 下，结尾再停）。
5. 列表滚动加回“偶尔不停 / 偶尔长停顿”。

## 决策

当前不改。等后续真机测试后，再决定移植服务器版完整模型，还是只做小幅参数调整。
