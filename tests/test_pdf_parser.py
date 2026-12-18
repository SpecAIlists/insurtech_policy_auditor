from pathlib import Path
from unittest.mock import patch

import pymupdf as pdf
import pytest

from app.services.pdf_parser import PDFParseError, extract_pdf_text, read_pages

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('name', ['osago-demo', 'kasko-demo', 'dms-demo'])
def test_generated_sample_pdfs_have_extractable_text(name):
    data = (ROOT / 'data' / 'samples' / f'{name}.pdf').read_bytes()
    text, pages = extract_pdf_text(data)
    assert pages >= 1
    assert len(text) > 200
    assert 'УЧЕБНЫЙ ОБРАЗЕЦ' in text


def test_rejects_non_pdf():
    with pytest.raises(PDFParseError):
        extract_pdf_text(b'not a pdf')


def test_corrupt_labels_use_ocr_without_overwriting_native_values():
    with pdf.open() as doc:
        page = doc.new_page()
        for i in range(5):
            page.insert_text((20, 50 + i * 18), '!"#$%' * 9, fontname="cour")
        page.insert_text((20, 200), "Hyundai Solaris", fontname="helv")
        data = doc.tobytes()
    tsv = ("5\t1\t1\t1\t1\t1\t65\t135\t75\t25\t91\tМодель\n"
           "5\t1\t1\t1\t1\t2\t65\t615\t75\t25\t80\tHynndai")
    with patch("app.services.pdf_parser._ocr", return_value=tsv):
        assert read_pages(data) == ["Модель\nHyundai Solaris"]
    with patch("app.services.pdf_parser._ocr", side_effect=PDFParseError("No OCR")):
        assert read_pages(data) == ["Hyundai Solaris"]
