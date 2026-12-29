"""Optional offline Windows OCR of a PNG supplied by the caller."""

import math
from io import BytesIO

from .session import Blocked

_MISSING = "缺少 Windows OCR 依赖。请在项目目录执行 uv sync --extra ocr。"


def _lines(result, scale, language):
    lines = []
    for line in result.lines:
        boxes = [word.bounding_rect for word in line.words]
        if not boxes:
            continue
        if len(lines) == 200:
            return {"language": language, "lines": lines, "truncated": True}
        # Enclose every word, rounding outwards in the original PNG pixel grid.
        rect = [
            math.floor(min(box.x for box in boxes) / scale),
            math.floor(min(box.y for box in boxes) / scale),
            math.ceil(max(box.x + box.width for box in boxes) / scale),
            math.ceil(max(box.y + box.height for box in boxes) / scale),
        ]
        lines.append({"text": line.text, "rect": rect})
    return {"language": language, "lines": lines, "truncated": False}


async def recognize(png: bytes, language: str = "") -> dict:
    """Read one capture in memory. Rectangles are [left, top, right, bottom)."""
    try:
        from PIL import Image
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter
    except ImportError, OSError:
        raise Blocked(_MISSING) from None

    try:
        engine = (
            OcrEngine.try_create_from_language(Language(language))
            if language
            else OcrEngine.try_create_from_user_profile_languages()
        )
    except ImportError:
        raise Blocked(_MISSING) from None
    except OSError, RuntimeError, TypeError, ValueError:
        engine = None
    if engine is None:
        raise Blocked("Windows OCR 无法使用该语言。请核对 BCP-47 语言标记和已安装的 OCR 语言包。")

    try:
        with Image.open(BytesIO(png), formats=["PNG"]) as image, DataWriter() as writer:
            limit = OcrEngine.max_image_dimension
            if max(image.size) > limit:
                raise Blocked("截图超出 Windows OCR 尺寸限制，请缩小捕获区域。")
            # Small type is easier to recognize when enlarged. Do not rescale large images.
            scale = max(1, min(3, min(limit, 2400) // max(image.size)))
            gray = image.convert("L")
            if scale > 1:
                gray = gray.resize(
                    (image.width * scale, image.height * scale), Image.Resampling.LANCZOS
                )
            writer.write_bytes(gray.tobytes())
            with SoftwareBitmap.create_copy_from_buffer(
                writer.detach_buffer(), BitmapPixelFormat.GRAY8, *gray.size
            ) as bitmap:
                result = await engine.recognize_async(bitmap)
            return _lines(result, scale, engine.recognizer_language.language_tag)
    except Blocked:
        raise
    except ImportError:
        # WinRT loads additional projections as it encounters result types.
        raise Blocked(_MISSING) from None
    except Image.DecompressionBombError, OSError, RuntimeError, TypeError, ValueError:
        raise Blocked("本机 OCR 无法识别该 PNG。请检查截图内容或重新选择区域。") from None
