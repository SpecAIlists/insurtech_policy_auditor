"""Opt-in transcription of selected PDF pages or a photograph."""
from __future__ import annotations

import io
import json
import re

import httpx
import pymupdf as pdf
from PIL import Image, ImageOps
from starlette.concurrency import run_in_threadpool

from app.services.gigachat import GigaChatError
from app.services.pdf_parser import PDFParseError, _pdf_lock

MAX_SIDE = 2200
MAX_PAGE_TEXT = 30000


def page_numbers(selection: str, count: int) -> list[int]:
    if not selection.strip():
        return list(range(1, count + 1))
    result = set()
    for part in selection.split(","):
        match = re.fullmatch(r"\s*(\d{1,5})(?:\s*[-–]\s*(\d{1,5}))?\s*", part)
        if not match:
            raise PDFParseError("Укажите номера страниц через запятую, например 1, 3-5.")
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last <= count:
            raise PDFParseError(f"Проверьте диапазон. В документе страниц — {count}.")
        result.update(range(first, last + 1))
    return sorted(result)


def reviewed_pages(raw: str | None, limit: int) -> dict[int, str]:
    if raw is None:
        return {}
    try:
        values = json.loads(raw)
        if not isinstance(values, dict) or not 1 <= len(values) <= limit:
            raise ValueError
        pages = {}
        for key, text in values.items():
            if (not re.fullmatch(r"[1-9][0-9]{0,4}", key) or int(key) > limit
                    or not isinstance(text, str) or not 1 <= len(text.strip()) <= MAX_PAGE_TEXT):
                raise ValueError
            pages[int(key)] = text.strip()
        return pages
    except (ValueError, RecursionError) as exc:
        raise PDFParseError("Проверьте текст и номера распознанных страниц.") from exc


def _pdf_page(data: bytes, limit: int, number: int | None = None):
    # Never hold the PyMuPDF lock during a model request or retain an entire book of bitmaps.
    try:
        with _pdf_lock, pdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass or not 1 <= len(doc) <= limit:
                raise PDFParseError(f"Нужен PDF без пароля, от 1 до {limit} страниц.")
            if number is None:
                return len(doc)
            page = doc[number - 1]
            scale = min(3, MAX_SIDE / max(page.rect.width, page.rect.height))
            return page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False).tobytes("jpeg", jpg_quality=91)
    except PDFParseError:
        raise
    except Exception as exc:
        raise PDFParseError("Не удалось открыть страницу PDF для распознавания.") from exc


def photo(data: bytes, *, render=True) -> bytes:
    try:
        with Image.open(io.BytesIO(data), formats=["JPEG", "PNG"]) as image:
            if image.width * image.height > 40000000:
                raise PDFParseError("Разрешение фото превышает 40 мегапикселей. Уменьшите снимок.")
            if not render:
                image.verify()
                return b""
            image.thumbnail((MAX_SIDE, MAX_SIDE))
            oriented = ImageOps.exif_transpose(image).convert("RGBA")
            page = Image.new("RGB", oriented.size, "white")
            page.paste(oriented, mask=oriented.getchannel("A"))
            output = io.BytesIO()
            page.save(output, "JPEG", quality=91)
            return output.getvalue()
    except PDFParseError:
        raise
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError) as exc:
        raise PDFParseError("Не удалось прочитать фото. Выберите корректное изображение JPG или PNG.") from exc


async def transcribe_pages(client, data: bytes, is_pdf: bool, selection: str, limit: int):
    count = await run_in_threadpool(_pdf_page, data, limit) if is_pdf else 1
    numbers = page_numbers(selection, count) if is_pdf else [1]
    result = []
    for number in numbers:
        if is_pdf:
            jpeg = await run_in_threadpool(_pdf_page, data, limit, number)
        else:
            jpeg = await run_in_threadpool(photo, data)
        try:
            text = await client.transcribe(jpeg)
        except (GigaChatError, httpx.RequestError) as exc:
            detail = str(exc) if isinstance(exc, GigaChatError) else "Нет связи с GigaChat."
            raise GigaChatError(f"Страница {number}. {detail}") from exc
        result.append({"number": number, "text": text})
    return result
