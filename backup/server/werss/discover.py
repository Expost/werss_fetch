"""导航层：从微信首页走到指定公众号的主页。

微信没有可用的 UI 树，也没有可用的深链，只能靠"通讯录 -> 公众号 -> 列表里找名字"。
列表按拼音排序，找不到就往下滑。
"""
from __future__ import annotations

import random
import time
import unicodedata

from .adb import Adb
from .vision import Vision

LIST_ACTIVITY = "BrandServiceIndexUI"
PROFILE_ACTIVITY = "ContactInfoUI"

_LOGGER = None


def set_logger(fn) -> None:
    """把导航细节接到调用方的日志里（手机端用它写进抓取记录）。"""
    global _LOGGER
    _LOGGER = fn


def _log(msg: str) -> None:
    if _LOGGER is None:
        return
    try:
        _LOGGER(msg)
    except Exception:
        pass


def activity(adb: Adb) -> str:
    try:
        return adb.current_activity()
    except Exception:
        return ""


def _bottom_texts(v: Vision) -> set[str]:
    """只识别屏幕底部一条，找 tab 栏文字（快，且不受正文干扰）。"""
    w, h = v.size()
    return {it.text.strip() for it in v.read(crop=(0, int(h * 0.86), w, h))}


def on_home(adb: Adb, v: Vision) -> bool:
    """是不是微信桌面（任意 tab）。

    关键点：微信 8.0.6x 里「聊天页」和「桌面」的 activity 都是 LauncherUI，
    只看 activity 会把"开着一个群聊"误判成已经回到首页。桌面一定有底部 tab 栏，
    聊天页没有，所以用底部 OCR 兜住。
    """
    act = activity(adb)
    if "LauncherUI" not in act or "webview" in act.lower():
        return False
    joined = "".join(_bottom_texts(v))
    ok = "通讯录" in joined and "微信" in joined
    if not ok:
        _log(f"底部没识别到 tab 栏：{joined[:30]!r}")
    return ok


def ensure_home(adb: Adb, v: Vision | None = None, tries: int = 8,
                deadline: float | None = None) -> bool:
    """回到微信桌面（任意 tab）。

    微信不在前台就先拉起来；在前台但停在聊天/资料页就一直退。
    只有 activity 看起来是 LauncherUI 时才花一次 OCR 确认底部 tab 栏，
    因为聊天页的 activity 也可能是 LauncherUI。
    """
    adb.shell("input keyevent 224")      # 保险：唤醒键不会把已亮的屏幕熄灭
    for i in range(tries):
        if deadline is not None and time.time() >= deadline:
            _log("回首页超时")
            return False
        act = activity(adb)
        if "com.tencent.mm" not in act:
            _log(f"微信不在前台（{act.split('/')[-1] or '未知'}），拉起")
            adb.shell("am start -n com.tencent.mm/.ui.LauncherUI")
            time.sleep(2.5)
            continue
        if "LauncherUI" in act and "webview" not in act.lower():
            if v is None or on_home(adb, v):
                return True
        if i == tries - 1:
            _log(f"退不到桌面（当前 {act.split('/')[-1]}）")
            break
        adb.keyevent(4)
        time.sleep(1.0 + random.random())
    # 最后一招：重新拉起微信再看一次
    if deadline is not None and time.time() >= deadline:
        return False
    adb.shell("am start -n com.tencent.mm/.ui.LauncherUI")
    time.sleep(2.5)
    if v is not None:
        return on_home(adb, v)
    return "LauncherUI" in activity(adb)


def _tap_tab_contacts(adb: Adb, v: Vision) -> None:
    """点底部「通讯录」tab。坐标会随导航栏高度变化，优先 OCR 定位。"""
    w, h = v.size()
    items = v.read(crop=(0, int(h * 0.86), w, h))
    hit = next((it for it in items if "通讯录" in it.text and len(it.text.strip()) <= 5), None)
    if hit:
        v.tap_item(hit)
    else:
        adb.tap(int(w * 0.375), int(h * 0.917))


def _on_contacts(v: Vision) -> bool:
    """标题栏是不是「通讯录」——防止点错 tab 之后在别的页面上乱点。"""
    w, h = v.size()
    items = v.read(crop=(0, int(h * 0.03), w, int(h * 0.12)))
    return any(it.text.strip().startswith("通讯录") for it in items)


def open_subscription_list(adb: Adb, v: Vision, max_reads: int = 3,
                           deadline: float | None = None) -> bool:
    act = activity(adb)
    if LIST_ACTIVITY in act:
        return True
    if PROFILE_ACTIVITY in act:
        # 上一轮抓完通常停在公众号主页。主页下面是会话页（点名字先进 ChattingUI，
        # 再点右上角进主页），再退一次才是公众号列表；两次 BACK 就能回到列表，
        # 不必回微信首页 -> 通讯录 -> 公众号 绕一圈（每轮省 10~20 秒 + 两次 OCR）。
        for _ in range(2):
            adb.keyevent(4)
            time.sleep(1.1)
            if LIST_ACTIVITY in activity(adb):
                _log("从公众号主页直接退回列表")
                return True

    w, h = v.size()
    for attempt in range(2):
        if deadline is not None and time.time() >= deadline:
            _log("打开公众号列表超时")
            return False
        if not ensure_home(adb, v, deadline=deadline):
            _log("回不到微信首页，放弃")
            return False

        _tap_tab_contacts(adb, v)
        time.sleep(1.5)
        if not _on_contacts(v):
            # 没切过去：可能还在聊天页，退一次重来
            _log(f"第 {attempt + 1} 次没切到通讯录（当前 {activity(adb).split('/')[-1]}）")
            adb.keyevent(4)
            time.sleep(1.0)
            continue

        # 「公众号」是通讯录里的第三/四行，位置基本固定；能 OCR 到就点文字
        items = v.read(crop=(0, int(h * 0.10), w, int(h * 0.55)))
        hit = v.find(items, "公众号", exact=True)
        if hit:
            v.tap_item(hit)
        else:
            adb.tap(int(w * 0.243), int(h * 0.338))
        time.sleep(2.2)
        if LIST_ACTIVITY in activity(adb):
            return True
        _log(f"第 {attempt + 1} 次没进公众号列表（当前 {activity(adb).split('/')[-1]}）")
        adb.keyevent(4)
        time.sleep(1.0)
    return False


def initial(name: str) -> str:
    """取首个字的拼音首字母，用于点右侧索引条。"""
    try:
        from pypinyin import lazy_pinyin
    except ImportError:
        return ""
    first = name.strip()[:1]
    if not first:
        return ""
    # 「长」在公众号名里通常读 chang（如「长赢指数投资」），但 pypinyin 默认
    # 取 zhang，点 Z 会找不到；微信列表按 C 排。
    if first == "长":
        return "C"
    if first.isascii():
        c = first.upper()
        return c if "A" <= c <= "Z" else ""
    py = lazy_pinyin(first)
    if not py or not py[0]:
        return ""
    c = py[0][0].upper()
    return c if "A" <= c <= "Z" else ""


def jump_by_index(adb: Adb, v: Vision, items, letter: str) -> bool:
    """点右侧 A-Z 索引条。用 A 和 # 的实测位置线性插值，避开 OCR 把 H 认成"工"的问题。"""
    if not letter:
        return False
    tops = {}
    for it in items:
        t = it.text.strip()
        if it.cx < v.size()[0] * 0.9 or len(t) > 2:
            continue
        if t in ("A", "＃", "#"):
            tops[t] = it.cy
    if "A" not in tops or not ("#" in tops or "＃" in tops):
        return False
    y_hash = tops.get("#") or tops.get("＃")
    idx = ord(letter) - ord("A")
    y = tops["A"] + (y_hash - tops["A"]) * idx / 26.0
    adb.tap(int(v.size()[0] * 0.972), int(y))
    time.sleep(1.8)
    return True


def _norm(s: str) -> str:
    """归一化：全半角、大小写、空格和标点都不算，OCR 认错标点时还能对上。"""
    s = unicodedata.normalize("NFKC", s or "")
    return "".join(ch for ch in s if ch.isalnum()).lower()


def same_name(a: str, b: str) -> bool:
    """两个名字是不是同一个号（忽略空格/标点/全半角/大小写）。"""
    na, nb = _norm(a), _norm(b)
    return bool(na) and na == nb


def _match(items, name: str):
    """先全等，再比归一化后的字符串，最后允许"包含"（名字至少 4 个字才用）。"""
    exact = [it for it in items if it.text.strip() == name]
    if exact:
        return exact
    want = _norm(name)
    if not want:
        return []
    same = [it for it in items if _norm(it.text) == want]
    if same:
        _log(f"名字归一化后命中：{same[0].text!r}")
        return same
    if len(want) >= 4:
        part = [it for it in items if want in _norm(it.text)]
        if part:
            _log(f"名字模糊命中：{part[0].text!r}")
        return part
    return []


def find_and_open(adb: Adb, v: Vision, name: str, max_screens: int = 4,
                  deadline: float | None = None) -> bool:
    """在公众号列表里找到 name 并点开，进入主页返回 True。

    不滑到顶：右侧 A-Z 索引条是固定悬浮的，任何时候点都能直接跳到该字母段，
    这也正是真人的用法。只有索引条识别失败时才退回滚动。
    """
    if not open_subscription_list(adb, v, deadline=deadline):
        return False

    items = v.read()
    jumped = False
    if not _match(items, name):
        letter = initial(name)
        jumped = jump_by_index(adb, v, items, letter)
        _log(f"点右侧索引 {letter}：{'成功' if jumped else '索引条没识别到，退回滚动'}")
        if not jumped:
            print("  索引条没识别到，退回滚动查找")
            v.scroll_list(v.size()[1])

    for i in range(max_screens):
        if deadline is not None and time.time() >= deadline:
            _log("在公众号列表里查找超时")
            return False
        items = v.read()
        # 只认名字匹配（精确 > 归一化 > 包含），模糊到聊天预览里的字样就会点偏
        exact = _match(items, name)
        if exact:
            v.tap_item(exact[0])
            time.sleep(2.0)
            if PROFILE_ACTIVITY in activity(adb):
                return True
            # 列表里点号进的是会话页，再点右上角才是公众号主页
            if "ChattingUI" in activity(adb):
                w, h = v.size()
                adb.tap(int(w * 0.935), int(h * 0.065))
                time.sleep(2.2)
                if PROFILE_ACTIVITY in activity(adb):
                    return True
                # 右上角点开的是别的东西（例如群聊资料页）：退回列表再来
                adb.keyevent(4)
                time.sleep(1.0)
                adb.keyevent(4)
                time.sleep(1.2)
                if LIST_ACTIVITY not in activity(adb):
                    print("  误进了非公众号页面，回不到列表")
                    return False
                continue
            # 没进去：可能只是差几行，往下挪一点再找
        v.scroll_list(v.size()[1])
    _log(f"扫了 {max_screens} 屏没找到「{name}」，当前可见："
         + "、".join(it.text.strip()[:10] for it in items[:6]))
    return False


def back_to_list(adb: Adb, tries: int = 4) -> bool:
    for _ in range(tries):
        if LIST_ACTIVITY in activity(adb):
            return True
        adb.keyevent(4)
        time.sleep(1.2)
    return LIST_ACTIVITY in activity(adb)
