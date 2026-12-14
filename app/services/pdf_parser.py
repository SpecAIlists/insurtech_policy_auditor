"""Read each physical PDF page, including raster inserts on otherwise digital pages."""
from __future__ import annotations

import os
import re
import subprocess
import shutil
import unicodedata
from pathlib import Path
from threading import Lock

import pymupdf as pdf

from app.config import get_settings


_pdf_lock = Lock()


class PDFParseError(ValueError):
    pass


def _ocr(page, rect, *, required=True, positioned=False) -> str:
    settings = get_settings()
    # Limit rendered dimensions even for oversized engineering drawings.
    scale = min(3.2, 3600 / max(rect.width, rect.height, 1))
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=rect, colorspace=pdf.csGRAY)
    raw = pix.samples
    if not raw or min(raw) > 245:
        return ""
    executable = settings.tesseract_cmd
    if os.name == "nt" and executable == "tesseract" and not shutil.which(executable):
        installed = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Tesseract-OCR" / "tesseract.exe"
        if installed.is_file():
            executable = str(installed)
    try:
        process = subprocess.run(
            [executable, "stdin", "stdout", "-l", settings.ocr_languages] + (["tsv"] if positioned else []),
            input=pix.tobytes("png"), capture_output=True, timeout=60, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PDFParseError(
            f"Страница {page.number + 1} требует OCR. Проверьте установку Tesseract "
            "и путь TESSERACT_CMD в .env."
        ) from exc
    if process.returncode or b"Failed loading language" in process.stderr:
        raise PDFParseError(
            f"Ошибка OCR на странице {page.number + 1}. Проверьте языки "
            f"{settings.ocr_languages} командой tesseract --list-langs."
        )
    result = process.stdout.decode("utf-8").strip()
    if required and not any(ch.isalnum() for ch in result):
        raise PDFParseError(f"На странице {page.number + 1} есть изображение, но текст не распознан. Проверьте качество скана.")
    return result


def page_spans(page):
    """Return decoded text spans in the rotated coordinate system used for previews."""
    spans = [s for block in page.get_text("dict", flags=0)["blocks"]
             for line in block.get("lines", []) for s in line["spans"]]
    fonts = {}
    for span in spans:
        fonts.setdefault(span["font"], []).append(span["text"])
    broken, legacy = set(), set()
    for name, parts in fonts.items():
        text = "".join(parts)
        if text.count("!") >= 8 and sum(text.count(c) for c in '!"#$%&') > len(text) * .2:
            broken.add(name)
        elif len(re.findall(r"[À-ÿ]{4,}", text)) >= 3 and not re.search("[а-яА-Я]", text):
            legacy.add(name)
    tokens = []
    for span in spans:
        text = span["text"].strip()
        if span["font"] in broken or not any(c.isalnum() for c in text):
            continue
        if span["font"] in legacy:
            try:
                text = text.encode("cp1252").decode("cp1251")
            except UnicodeError:
                pass
        tokens.append((pdf.Rect(span["bbox"]) * page.rotation_matrix, text, span["font"]))
    return tokens, broken


def ocr_words(page):
    tsv = _ocr(page, page.rect, positioned=True)
    scale = min(3.2, 3600 / max(page.rect.width, page.rect.height, 1))
    for row in tsv.splitlines():
        cols = row.split("\t", 11)
        if len(cols) != 12 or cols[0] != "5" or not cols[11].strip():
            continue
        x, y, w, h = (int(n) / scale for n in cols[6:10])
        yield tuple(cols[2:5]), pdf.Rect(x, y, x + w, y + h), cols[11].strip()


def _repair_mixed_fonts(page, raw):
    """Keep legible PDF spans, using positional OCR for corrupt font runs only."""
    if len(raw) < 150 or sum(raw.count(c) for c in '!"#$%&') < len(raw) * .15:
        return raw
    spans, broken = page_spans(page)
    if not broken:
        return raw
    tokens = [(box, text) for box, text, _ in spans]
    native = [box for box, _ in tokens]
    try:
        for _, box, text in ocr_words(page):
            center = (box.tl + box.br) / 2
            if not any(center in rect for rect in native):
                tokens.append((box, text))
    except PDFParseError:
        if not tokens:
            raise
    lines = []
    for box, text in sorted(tokens, key=lambda pair: pair[0].y0 + pair[0].y1):
        middle = (box.y0 + box.y1) / 2
        if not lines or middle - lines[-1][0] > max(2, min(box.height * .45, 5)):
            lines.append((middle, []))
        lines[-1][1].append((box.x0, text))
    return "\n".join(" ".join(t for _, t in sorted(line)) for _, line in lines) or raw


def _broken_text(text):
    """Check individual lines so a readable header cannot mask broken body text."""
    for line in text.splitlines():
        chars = [c for c in line if not c.isspace()]
        if not chars:
            continue
        damaged = sum(c == "\ufffd" or unicodedata.category(c) in {"Co", "Cc"} for c in chars)
        if damaged and damaged * 12 >= len(chars):
            return True
        # Mis-mapped Cyrillic fonts often decode to a mixture of IPA, Latin
        # Extended-B and modifier letters. Ordinary accented names are valid.
        odd = sum(0x0180 <= ord(c) <= 0x02FF or 0x1D00 <= ord(c) <= 0x1DBF for c in chars)
        if odd >= 3 and odd * 5 >= len(chars):
            return True
    return False


def _recover_font_text(page):
    """Try the embedded font's own Unicode map for Identity-H TrueType fonts."""
    with pdf.open() as copy:
        copy.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        for xref, _, _, _, _, encoding in copy[0].get_fonts():
            if encoding != "Identity-H":
                continue
            descendants = copy.xref_get_key(xref, "DescendantFonts")[1].strip("[] ").split()
            if len(descendants) != 3 or not descendants[0].isdigit():
                continue
            child = int(descendants[0])
            if copy.xref_get_key(child, "Subtype")[1] != "/CIDFontType2":
                continue
            if copy.xref_get_key(child, "CIDToGIDMap")[1] not in {"null", "/Identity"}:
                continue
            # Each trial is isolated. Keep it only if corruption disappears and
            # already readable lines survive the change verbatim.
            kind, target = copy.xref_get_key(xref, "ToUnicode")
            if kind != "xref":
                continue
            key = int(target.split()[0])
            original = copy.xref_stream(key)
            if not original:
                continue
            before = copy[0].get_text("text", sort=True)
            if not _broken_text(before):
                return before.strip()
            blob = copy.extract_font(xref)[3]
            if not blob:
                continue
            font = pdf.Font(fontbuffer=blob)
            codes = {}
            for char in font.valid_codepoints():
                if char <= 0xffff and chr(char).isprintable():
                    gid = font.has_glyph(char)
                    if gid:
                        codes.setdefault(gid, char)
            if not codes:
                continue
            lines = ["/CIDInit /ProcSet findresource begin 12 dict begin begincmap",
                     "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
                     "/CMapName /Recovered def /CMapType 2 def",
                     "1 begincodespacerange <0000> <FFFF> endcodespacerange"]
            pairs = [f"<{g:04x}> <{c:04x}>" for g, c in codes.items()]
            for i in range(0, len(pairs), 100):
                batch = pairs[i:i+100]
                lines.extend([f"{len(batch)} beginbfchar", *batch, "endbfchar"])
            lines.append("endcmap CMapName currentdict /CMap defineresource pop end end")
            copy.update_stream(key, "\n".join(lines).encode("ascii"))
            # Reopen to bypass MuPDF's loaded font cache.
            with pdf.open(stream=copy.tobytes(), filetype="pdf") as trial:
                after = trial[0].get_text("text", sort=True)
            good = [line.strip() for line in before.splitlines() if line.strip() and not _broken_text(line)]
            if (any(c.isalpha() for c in after) and not _broken_text(after)
                    and all(line in after for line in good)
                    and len(after.split()) >= max(1, len(before.split()) // 2)):
                return after.strip()
            copy.update_stream(key, original)
    return ""


def _page_text(page) -> str:
    text = _repair_mixed_fonts(page, page.get_text("text", sort=True).strip())
    if _broken_text(text):
        try:
            text = _recover_font_text(page)
        except (RuntimeError, ValueError, TypeError):
            text = ""
        if not text:
            text = _ocr(page, page.rect)
            if _broken_text(text):
                raise PDFParseError(f"Страница {page.number + 1}: OCR не восстановил читаемый текст.")
            return text
    if not any(c.isalnum() for c in text) or text.count("\ufffd") > max(2, len(text) // 50):
        return _ocr(page, page.rect)
    # A digital header or page number can coexist with a scanned body. OCR the
    # large image region whenever its own text layer is absent or very sparse.
    regions = set()
    for image in page.get_image_info():
        rect = pdf.Rect(image["bbox"]) & (page.rect * page.derotation_matrix)
        if rect.is_empty or rect.get_area() < page.rect.get_area() * 0.035:
            continue
        words = page.get_text("words", clip=rect)
        text_height = max((w[3] for w in words), default=0) - min((w[1] for w in words), default=0)
        if len(words) < 12 or text_height < rect.height * 0.3:
            regions.add(tuple(rect))
    for coords in sorted(regions, key=lambda r: (r[1], r[0])):
        region = pdf.Rect(coords) * page.rotation_matrix
        # A logo or seal on a digital page may legitimately contain no OCR text.
        part = _ocr(page, region, required=region.get_area() >= page.rect.get_area() * 0.4)
        if part and part not in text:
            text += "\n" + part
    return text


def read_pages(data: bytes, max_pages: int = 100, *, reviewed: dict[int, str] | None = None,
               allow_unreadable=()) -> list[str]:
    try:
        with _pdf_lock, pdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass:
                raise PDFParseError("PDF защищён паролем. Загрузите копию с открытым доступом.")
            if len(doc) > max_pages:
                raise PDFParseError(f"В PDF {len(doc)} страниц, лимит сервиса — {max_pages}.")
            reviewed = reviewed or {}
            if any(not 1 <= i <= len(doc) for i in reviewed):
                raise PDFParseError("Номер распознанной страницы вне документа.")
            pages = []
            for i, page in enumerate(doc, 1):
                try:
                    pages.append(reviewed[i] if i in reviewed else _page_text(page))
                except PDFParseError:
                    if i not in allow_unreadable:
                        raise
                    pages.append("")
            if not any(pages) and not allow_unreadable:
                raise PDFParseError("В документе не найден читаемый текст.")
            return pages
    except PDFParseError:
        raise
    except Exception as exc:
        raise PDFParseError("Не удалось прочитать PDF. Проверьте, открывается ли файл.") from exc


def extract_pdf_text(file_bytes: bytes, max_pages: int = 100) -> tuple[str, int]:
    pages = read_pages(file_bytes, max_pages)
    return "\n\n".join(f"[Страница {i}]\n{text}" for i, text in enumerate(pages, 1)), len(pages)
