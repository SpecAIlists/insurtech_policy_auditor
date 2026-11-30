from __future__ import annotations
from io import BytesIO
from pypdf import PdfReader


class PDFParseError(ValueError):
    pass


def extract_pdf_text(file_bytes: bytes, max_pages: int = 100) -> tuple[str, int]:
    try:
        reader = PdfReader(BytesIO(file_bytes), strict=False)
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:
                raise PDFParseError("PDF защищён паролем и не может быть прочитан.") from exc
        pages = reader.pages
        if len(pages) > max_pages:
            raise PDFParseError(f"В PDF {len(pages)} страниц; лимит сервиса — {max_pages}.")
        chunks = []
        for index, page in enumerate(pages, start=1):
            try:
                content = page.extract_text() or ""
            except Exception:
                content = ""
            if content.strip():
                chunks.append(f"[Страница {index}]\n{content.strip()}")
        text = "\n\n".join(chunks).strip()
        if len(text) < 80:
            raise PDFParseError(
                "В PDF не найден текстовый слой. Возможно, это скан: для такой версии нужен OCR, "
                "который пока не подключён. Попробуйте PDF с выделяемым текстом."
            )
        return text, len(pages)
    except PDFParseError:
        raise
    except Exception as exc:
        raise PDFParseError(f"Не удалось прочитать PDF: {exc}") from exc
