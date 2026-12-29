import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from better_windows_mcp import ocr
from better_windows_mcp.session import Blocked


def word(x, y, width, height):
    return SimpleNamespace(bounding_rect=SimpleNamespace(x=x, y=y, width=width, height=height))


class OcrTests(unittest.IsolatedAsyncioTestCase):
    def test_boxes_map_back_to_png(self):
        line = SimpleNamespace(text="检 查 2048", words=[word(10, 21, 5, 10), word(30, 20, 7, 9)])
        result = ocr._lines(SimpleNamespace(lines=[line]), 3, "zh-Hans-CN")
        self.assertEqual(result["lines"], [{"text": line.text, "rect": [3, 6, 13, 11]}])
        self.assertEqual(result["language"], "zh-Hans-CN")
        self.assertFalse(result["truncated"])

    def test_line_limit_and_empty_lines(self):
        line = SimpleNamespace(text="2048", words=[word(0, 0, 32, 10)])
        result = SimpleNamespace(lines=[SimpleNamespace(words=[])] + [line] * 200)
        self.assertFalse(ocr._lines(result, 1, "en")["truncated"])
        result.lines.append(line)
        capped = ocr._lines(result, 1, "en")
        self.assertTrue(capped["truncated"])
        self.assertEqual(len(capped["lines"]), 200)

    async def test_missing_optional_dependency(self):
        with (
            patch.dict(sys.modules, {"winrt.windows.media.ocr": None}),
            self.assertRaisesRegex(Blocked, "extra ocr"),
        ):
            await ocr.recognize(b"")

    async def test_invalid_language_has_safe_error(self):
        projections = {
            "winrt.windows.globalization": SimpleNamespace(Language=str),
            "winrt.windows.graphics.imaging": SimpleNamespace(
                BitmapPixelFormat=None, SoftwareBitmap=None
            ),
            "winrt.windows.media.ocr": SimpleNamespace(
                OcrEngine=SimpleNamespace(try_create_from_language=lambda _: None)
            ),
            "winrt.windows.storage.streams": SimpleNamespace(DataWriter=None),
        }
        with (
            patch.dict(sys.modules, projections),
            self.assertRaisesRegex(Blocked, "语言包") as caught,
        ):
            await ocr.recognize(b"", "invalid language string")
        self.assertNotIn("invalid language string", str(caught.exception))
