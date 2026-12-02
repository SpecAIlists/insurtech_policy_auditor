from pathlib import Path

import pytest

from app.services.pdf_parser import PDFParseError, extract_pdf_text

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
