"""Integration contracts. Model responses are controlled except in the opt-in live test."""
import json
import os
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pymupdf as pdf
from fastapi.testclient import TestClient

from app import main
from app.services.pdf_parser import PDFParseError, read_pages

FIXTURE = Path(__file__).parent / "fixtures" / "equipment.pdf"
EXCLUSION = "Если техника пострадала от конденсата, ремонт оплачивает сам владелец."


class DocumentFlowTests(unittest.TestCase):
    def setUp(self):
        self.api = TestClient(main.app)

    def upload(self):
        return self.api.post("/api/analyze", files={"file": ("unknown.pdf", FIXTURE.read_bytes(), "application/pdf")})

    def test_new_layout_and_late_endorsement_through_api(self):
        seen = []

        async def reply(prompt, **kwargs):
            if "ТЕКСТ ПОЛИСА:" in prompt:
                seen.append(prompt)
                part = prompt.split("ТЕКСТ ПОЛИСА:", 1)[1]
                items = []
                if EXCLUSION in part:
                    key = "passage" if '"passage"' in prompt else "exclusions"
                    items.append({"key": key, "quote": EXCLUSION, "value": EXCLUSION})
                return json.dumps({"items": items})
            if "ЦИТАТЫ:" in prompt:
                return json.dumps({"answer": "Ремонт за счёт владельца.", "refs": [1], "status": "вероятно не покрывается"})
            return "Пояснение по договору."

        model = AsyncMock()
        model.complete.side_effect = reply
        with patch.object(main.workflow, "gigachat", model):
            analysis = self.upload()
            self.assertEqual(analysis.status_code, 200, analysis.text)
            data = analysis.json()
            self.assertNotIn("pages", data)
            self.assertEqual(data["page_count"], 8)
            self.assertEqual(data["fields"]["exclusions"]["citations"][0]["pages"], [8])
            self.assertIsNone(data["fields"]["policy_number"])
            self.assertGreater(len(seen), 2)
            self.assertTrue(any("185 000 руб." in p for p in seen))
            for endpoint, key in (("ask", "question"), ("simulate", "event")):
                response = self.api.post("/api/" + endpoint, json={"analysis_id": data["analysis_id"], key: "Проектор вышел из строя от конденсата."})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn("Стр. 8", response.json().get("result") or response.json()["answer"])

    def test_missing_model_has_no_analysis_id(self):
        with patch.object(main.workflow, "gigachat", configured=False):
            response = self.upload()
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("analysis_id", response.json())

    def test_invalid_uploads(self):
        for name, blob, status in (("a.docx", b"text", 400), ("a.pdf", b"txt", 400), ("a.pdf", b"%PDF-1.6 broken", 422)):
            with self.subTest(name=name, blob=blob):
                response = self.api.post("/api/analyze", files={"file": (name, blob)})
                self.assertEqual(response.status_code, status)

    def test_scan_and_image_insert_use_real_ocr(self):
        import shutil
        if not shutil.which("tesseract"):
            self.skipTest("Tesseract is required for this integration test")
        with pdf.open() as raster, pdf.open() as mixed:
            source = raster.new_page(width=460, height=160)
            source.insert_text((25, 70), "Flood damage is excluded.", fontsize=20)
            png = source.get_pixmap(matrix=pdf.Matrix(2, 2)).tobytes("png")
            for title in ("", "Appendix"):
                page = mixed.new_page(width=480, height=400)
                if title:
                    page.insert_text((14, 32), title)
                page.insert_image(pdf.Rect(10, 70, 470, 230), stream=png)
            data = mixed.tobytes()
        with patch.object(main.settings, "ocr_languages", "eng"):
            pages = read_pages(data)
        self.assertEqual(len(pages), 2)
        for text in pages:
            self.assertIn("Flood damage is excluded", text)
        self.assertIn("Appendix", pages[1])
        with patch.object(main.settings, "tesseract_cmd", "tesseract-missing-binary"):
            with self.assertRaisesRegex(PDFParseError, "Страница 1"):
                read_pages(data)

    @unittest.skipUnless(os.getenv("RUN_LIVE_POLICY_TEST") == "1", "enable explicitly to use the GigaChat API")
    def test_live_unseen_policy(self):
        response = self.upload()
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        fields = data["fields"]
        self.assertIn("185 000", str(fields["insurance_sum"]["value"]))
        self.assertIn("7 300", str(fields["premium"]["value"]))
        self.assertTrue(any(e["pages"] == [8] and "конденсат" in e["quote"] for e in fields["exclusions"]["citations"]))
        response = self.api.post("/api/simulate", json={"analysis_id": data["analysis_id"], "event": "Проектор сломался от конденсата во время перевозки."})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "вероятно не покрывается")
