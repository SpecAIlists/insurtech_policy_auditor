from pathlib import Path
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
FONT_CANDIDATES = [
    Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
    Path('/usr/share/fonts/dejavu/DejaVuSans.ttf'),
]
FONT = next((p for p in FONT_CANDIDATES if p.exists()), None)
if FONT:
    pdfmetrics.registerFont(TTFont('DejaVu', str(FONT)))
    font_name = 'DejaVu'
else:
    font_name = 'Helvetica'

styles = getSampleStyleSheet()
styles.add(ParagraphStyle(name='PolicyTitle', parent=styles['Title'], fontName=font_name, fontSize=15, leading=19, alignment=TA_CENTER, spaceAfter=10))
styles.add(ParagraphStyle(name='PolicyBody', parent=styles['BodyText'], fontName=font_name, fontSize=9.3, leading=13.2, spaceAfter=5))
styles.add(ParagraphStyle(name='PolicyHeading', parent=styles['Heading2'], fontName=font_name, fontSize=10.5, leading=14, spaceBefore=8, spaceAfter=3))

for txt in (ROOT / 'data' / 'samples').glob('*.txt'):
    output = txt.with_suffix('.pdf')
    story = []
    first = True
    for raw in txt.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line:
            story.append(Spacer(1, 2.5))
            continue
        if first:
            story.append(Paragraph(escape(line), styles['PolicyTitle']))
            first = False
        elif line.isupper() and len(line) < 90:
            story.append(Paragraph(escape(line), styles['PolicyHeading']))
        else:
            story.append(Paragraph(escape(line), styles['PolicyBody']))
    doc = SimpleDocTemplate(str(output), pagesize=A4, rightMargin=18*mm, leftMargin=18*mm, topMargin=16*mm, bottomMargin=16*mm, title=f'Учебный образец {txt.stem}')
    doc.build(story)
    print(output)
