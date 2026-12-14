"""Locate reviewed handwriting on the same rotated page as the JPEG preview."""
from __future__ import annotations

import io
import re
from itertools import groupby

import pymupdf as pdf
from PIL import Image

from app.services.pdf_parser import PDFParseError, _pdf_lock, ocr_words, page_spans

_PREFIX = re.compile(r"^\s*\[\s*(-?\d+(?:\.\d+)?(?:\s*[,;]\s*-?\d+(?:\.\d+)?){3})\s*\]\s*")
_SCRIPT = re.compile(r"script|handwrit|cursive|birchctt|inkfree|monotypecorsiva|mistral", re.I)


def _records(transcription):
    for line in transcription.splitlines():
        match = _PREFIX.match(line)
        box = None
        if match:
            coords = [float(v) / 1000 for v in re.split("[,;]", match[1])]
            x, y, right, bottom = coords
            if 0 <= x < right <= 1 and 0 <= y < bottom <= 1 and bottom - y <= .3:
                box = coords
            line = line[match.end():]
        line = line.strip()
        if line and line.casefold() not in {"[нет пометок]", "[нет текста]"}:
            yield line, box


def _relative(rect, bounds):
    r = rect & bounds
    if not r.is_empty:
        return [r.x0 / bounds.width, r.y0 / bounds.height, r.x1 / bounds.width, r.y1 / bounds.height]


def _scan_rows(page):
    rows = []
    for _, group in groupby(ocr_words(page), key=lambda word: word[0]):
        rect = pdf.Rect()
        words = []
        for _, box, text in group:
            rect |= box
            words.append(text)
        rows.append((" ".join(words), rect))
    # A cursive word can straddle two OCR blocks. Keep both transcript strings
    # clickable, but include the neighbouring fragment in each highlight.
    areas = [pdf.Rect(rect) for _, rect in rows]
    ordered = sorted(range(len(rows)), key=lambda i: rows[i][1].y0)
    for pos, i in enumerate(ordered):
        rect = rows[i][1]
        for j in ordered[pos + 1:]:
            other = rows[j][1]
            if other.y0 >= rect.y1:
                break
            if (other.y0 + other.height / 2 <= rect.y1
                    and max(other.x0 - rect.x1, rect.x0 - other.x1) < min(rect.height, other.height) * .5):
                areas[i] |= other
                areas[j] |= rect
    for (text, _), area in zip(rows, areas):
        yield text, area


def _page_rows(data, number, need_ocr):
    with _pdf_lock, pdf.open(stream=data, filetype="pdf") as doc:
        page = doc[number - 1]
        bounds = page.rect
        spans, _ = page_spans(page)
        rows = [(text, _relative(rect, bounds), "pdf", bool(_SCRIPT.search(font)))
                for rect, text, font in spans]
        # Never OCR a digital-only page a second time just to find a label.
        if not spans or (need_ocr and page.get_image_info()):
            try:
                for text, rect in _scan_rows(page):
                    rows.append((text, _relative(rect, bounds), "ocr", False))
            except PDFParseError:
                pass  # The vision-only path also works without Tesseract.
        return [row for row in rows if row[1]]


def _key(text):
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def _numbers(key):
    # Tesseract frequently reads groups of zeros in handwritten amounts as OOO.
    return re.findall(r"\d+", re.sub(r"(?<=\d) [oо0]{3}\b", "000", key))


def _locate(key, rows):
    """Match only a unique line. Repeated amounts cannot identify a location."""
    numbers = _numbers(key)
    matches = []
    for text, box, source, _ in rows:
        other = _key(text)
        if not other:
            continue
        if key == other:
            score = 3
        elif len(key) >= 4 and f" {key} " in f" {other} ":
            score = 2
        elif len(other) >= 4 and key.endswith(" " + other):
            score = 2
        elif source == "ocr" and numbers and sum(map(len, numbers)) >= 4 and numbers == _numbers(other):
            score = 1
        else:
            continue
        matches.append((score, box, source))
    if matches:
        best = max(item[0] for item in matches)
        top = [(box, source) for score, box, source in matches if score == best]
        if len(top) == 1:
            return top[0]
    return None, None


def _has_ink(image, box):
    left, top, right, bottom = [round(v * dim) for v, dim in zip(box, image.size * 2)]
    if right <= left or bottom <= top:
        return False
    histogram = image.crop((left, top, right, bottom)).histogram()
    return sum(histogram[:175]) >= max(6, (right - left) * (bottom - top) * .005)


def locate_notes(data, number, jpeg, original, transcription):
    """Keep location metadata separate from both editable text and policy evidence."""
    records = list(_records(transcription))
    rows = _page_rows(data, number, bool(records))
    notes = []
    base = " ".join(original.casefold().split())
    additions = []
    image = None
    for line, estimate in records:
        if original and " ".join(line.casefold().split()) in base:
            continue
        box, source = _locate(_key(line), rows)
        if not box and estimate:
            if image is None:
                with Image.open(io.BytesIO(jpeg)) as preview:
                    image = preview.convert("L")
            if _has_ink(image, estimate):
                box, source = estimate, "estimate"
        if original and line in additions:
            continue
        additions.append(line)
        notes.append({"text": line, "box": box, "source": source, "suggestion": bool(original)})
    # Script font entries (including filled forms) may already be in the PDF text.
    # OCR rows on scans can also be clicked directly in the editor.
    for text, box, source, script in rows:
        if original and (script or source == "ocr") and text in original:
            notes.append({"text": text, "box": box, "source": source, "suggestion": False})
    return "\n".join(additions), notes
