import io
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backup" / "phone"))
sys.path.insert(0, str(ROOT / "backup" / "server"))

from mobile.device import LocalDevice
from mobile import vision_local


def _img(w=90, h=160, color=(30, 60, 90), box=None):
    img = Image.new("RGB", (w, h), color)
    if box:
        ImageDraw.Draw(img).rectangle(box, fill=(255, 255, 255))
    return img


class FakeDev:
    def __init__(self, images=None, size=(1080, 2160)):
        self.images = list(images or [])
        self.size = size
        self.shots = 0

    def screencap(self):
        self.shots += 1
        if len(self.images) > 1:
            return self.images.pop(0)
        return self.images[0]

    def screen_size(self):
        return self.size

    def tap(self, *a):
        pass


class RawScreenTests(unittest.TestCase):
    def _raw(self, img):
        w, h = img.size
        return struct.pack("<IIII", w, h, 1, 1) + img.convert("RGBA").tobytes()

    def test_raw_screencap_is_decoded_like_png(self):
        img = _img(80, 120)
        raw = self._raw(img)
        png = io.BytesIO()
        img.save(png, "PNG")

        class Dev(LocalDevice):
            def __init__(self):
                self.cmds = []

            def sh(self, cmd, binary=False, timeout=40.0):
                self.cmds.append(cmd)
                return raw if cmd == "screencap" else png.getvalue()

        dev = Dev()
        out = dev.screencap()
        self.assertEqual(out.tobytes(), img.tobytes())
        self.assertEqual(dev.cmds, ["screencap"])       # 成功时不该退回 PNG

    def test_raw_failure_falls_back_to_png(self):
        img = _img(80, 120)
        png = io.BytesIO()
        img.save(png, "PNG")
        bad_raw = struct.pack("<IIII", 80, 120, 2, 1) + b"\x00" * (80 * 120 * 4)

        class Dev(LocalDevice):
            def sh(self, cmd, binary=False, timeout=40.0):
                return bad_raw if cmd == "screencap" else png.getvalue()

        out = Dev().screencap()
        self.assertEqual(out.tobytes(), img.tobytes())


class OcrCacheTests(unittest.TestCase):
    def setUp(self):
        self.calls = 0
        self.real_read = vision_local.ocr_lite.read

        def fake_read(img):
            self.calls += 1
            return []

        vision_local.ocr_lite.read = fake_read

    def tearDown(self):
        vision_local.ocr_lite.read = self.real_read

    def test_same_screen_reuses_ocr(self):
        dev = FakeDev([_img(box=(0, 0, 45, 160))])
        v = vision_local.LocalVision(dev)
        v.read()
        v.read()
        self.assertEqual(self.calls, 1)
        self.assertEqual(dev.shots, 2)      # 仍然截图，但只 OCR 一次

    def test_changed_screen_runs_ocr_again(self):
        dev = FakeDev([_img(box=(0, 0, 45, 160)), _img(box=(45, 0, 90, 160))])
        v = vision_local.LocalVision(dev)
        v.read()
        v.read()
        self.assertEqual(self.calls, 2)

    def test_crop_reads_are_not_cached(self):
        dev = FakeDev([_img(color=(10, 20, 30))])
        v = vision_local.LocalVision(dev)
        v.read(crop=(0, 0, 80, 80))
        v.read(crop=(0, 0, 80, 80))
        self.assertEqual(self.calls, 2)


class NavigationShortcutTests(unittest.TestCase):
    def _adb(self, transitions):
        class Adb:
            def __init__(self):
                self.act = "com.tencent.mm/.plugin.profile.ui.ContactInfoUI"
                self.transitions = list(transitions)
                self.keys = 0

            def current_activity(self):
                return self.act

            def keyevent(self, code):
                self.keys += 1
                if self.transitions:
                    self.act = self.transitions.pop(0)

        return Adb()

    class V:
        def size(self):
            raise AssertionError("走捷径时不该读屏幕")

        def read(self, crop=None):
            raise AssertionError("走捷径时不该 OCR")

    def test_profile_back_to_list_skips_home(self):
        from werss import discover

        adb = self._adb(["com.tencent.mm/.plugin.brandservice.ui.BrandServiceIndexUI"])
        self.assertTrue(discover.open_subscription_list(adb, self.V()))
        self.assertEqual(adb.keys, 1)

    def test_profile_back_through_chatting_then_list(self):
        from werss import discover

        # 主页 -> 会话页 -> 公众号列表：两次 BACK 也应直接回到列表
        adb = self._adb(["com.tencent.mm/.ui.chatting.ChattingUI",
                         "com.tencent.mm/.plugin.brandservice.ui.BrandServiceIndexUI"])
        self.assertTrue(discover.open_subscription_list(adb, self.V()))
        self.assertEqual(adb.keys, 2)


if __name__ == "__main__":
    unittest.main()
