import asyncio
import io
import json
from unittest.mock import AsyncMock, patch

import httpx
import pymupdf as pdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import main
from app.services.extractor import _claim_vehicle
from app.services.gigachat import GigaChatClient, GigaChatError
from app.services.handwriting import page_numbers
from app.services.note_locations import locate_notes
from app.services.pdf_parser import PDFParseError, read_pages

api = TestClient(main.app)


def test_handwriting_control_requires_a_running_route():
    page = api.get("/").text
    assert 'id="handwriting" data-url="/api/handwriting"' in page
    old_routes = [route for route in main.app.routes if route.name != "handwriting"]
    with patch.object(main.app.router, "routes", old_routes):
        page = api.get("/").text
        assert 'id="handwriting"' not in page
        assert 'accept="application/pdf,.pdf"' in page
        assert "Обычный разбор PDF доступен" in page


def test_ranges_keep_page_numbers_and_reject_invalid_input():
    assert page_numbers("", 2) == [1, 2]
    assert page_numbers("3, 1-2, 2", 4) == [1, 2, 3]
    for selection in ("0", "5", "1, 2-", "2-1", "1-999999999", "x"):
        with pytest.raises(PDFParseError):
            page_numbers(selection, 4)


def test_mixed_pdf_only_sends_selected_page_and_uses_corrected_text():
    with pdf.open() as doc:
        doc.new_page().insert_text((20, 50), "Printed first page")
        doc.new_page().insert_text((20, 50), "Original layer")
        files = {"file": ("sample.pdf", doc.tobytes(), "application/pdf")}

    with patch.object(main.workflow, "gigachat", AsyncMock()) as model, patch.object(
        main.workflow, "analyze", return_value={"fields": {}}
    ) as analyze:
        async def first_pass(*args):
            model.transcribe.assert_not_awaited()
            return {"fields": {}}
        analyze.side_effect = first_pass
        model.transcribe.return_value = "[100,200,600,300] Сумма 1500"
        draft = api.post("/api/handwriting", files=files, data={"pages": "2"})
        analyze.assert_awaited_once_with(["Printed first page", "Original layer"], "sample.pdf")
        assert draft.json()["pages"] == [{"number": 2, "text": "Original layer", "has_base": True,
                                         "suggestions": "Сумма 1500", "warning": "",
                                         "notes": [{"text": "Сумма 1500", "source": None,
                                                    "box": None, "suggestion": True}]}]
        assert draft.json()["baseline"]["analysis_id"] in main.ANALYSES
        model.transcribe.assert_awaited_once()
        assert model.transcribe.await_args.kwargs["original"] == "Original layer"
        assert model.transcribe.await_args.kwargs["locate"] is True
        assert model.transcribe.await_args.args[0].startswith(b"\xff\xd8")
        model.complete.assert_not_awaited()

    with patch.object(main.workflow, "analyze", return_value={"fields": {}}) as analyze:
        result = api.post("/api/analyze", files=files, data={"transcript": json.dumps({"2": "Сумма 15000"})})
        assert result.status_code == 200
        assert "стр. 2" in result.json()["ai_warning"]
        assert "pages" not in result.json()
        assert analyze.await_args.args[0] == ["Printed first page", "Сумма 15000"]
        for invalid in ("{}", "bad", '{"1":" "}', '{"3":"A"}', '{"1":100}'):
            assert api.post("/api/analyze", files=files, data={"transcript": invalid}).status_code == 422
        analyze.assert_awaited_once()


def test_preview_is_local_and_uses_physical_page_number():
    with pdf.open() as doc:
        doc.new_page()
        second = doc.new_page(width=400, height=200)
        second.draw_rect(second.rect, fill=(1, 0, 0))
        files = {"file": ("sample.pdf", doc.tobytes())}
    with patch.object(main.workflow, "gigachat", AsyncMock()) as model:
        result = api.post("/api/handwriting/preview", files=files, data={"page": 2})
        assert result.headers["cache-control"] == "no-store"
        image = Image.open(io.BytesIO(result.content))
        assert image.width == 2 * image.height
        assert image.getpixel((100, 100))[0] > 245 and image.getpixel((100, 100))[1] < 10
        for invalid in [0, 3]:
            assert api.post("/api/handwriting/preview", files=files, data={"page": invalid}).status_code == 422
        model.transcribe.assert_not_awaited()


def test_note_locations_use_rotated_pdf_and_strip_coordinates():
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=200)
        page.insert_text((20, 50), "Solaris")
        page.set_rotation(90)
        data = doc.tobytes()
    text, notes = locate_notes(data, 1, b"", "", "[10,20,90,40] Solaris\n[800,700,400,600] invalid")
    assert text == "Solaris\ninvalid"
    assert notes[0]["source"] == "pdf"
    left, top, right, bottom = notes[0]["box"]
    assert left < .75 < right and top == pytest.approx(.05) and bottom < .2
    assert not notes[1]["box"]


def test_scan_location_prefers_unique_ocr_line_to_inaccurate_model_box():
    with pdf.open() as doc:
        doc.new_page(width=400, height=200)
        data = doc.tobytes()
    words = [(1, pdf.Rect(10, 100, 40, 120), "15"), (1, pdf.Rect(40, 100, 100, 120), "OOO")]
    with patch("app.services.note_locations.ocr_words", return_value=words):
        _, notes = locate_notes(data, 1, b"", "15 OOO", "[10,20,90,40] Франшиза 15 000")
        assert notes[0]["source"] == "ocr"
        assert notes[0]["box"] == [.025, .5, .25, .6]
        assert not notes[1]["suggestion"]


def test_ambiguous_locations_and_unverified_vision_estimate():
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=200)
        page.insert_text((20, 50), "Solaris")
        page.insert_text((20, 120), "Solaris")
        jpeg = page.get_pixmap().tobytes("jpeg")
        data = doc.tobytes()
    _, notes = locate_notes(data, 1, jpeg, "", "Solaris\n[20,160,180,270] Other")
    assert notes[0]["box"] is None
    assert notes[1]["source"] == "estimate"
    assert notes[1]["box"] == [.02, .16, .18, .27]


def test_visual_failure_preserves_pdf_text():
    with pdf.open() as doc:
        doc.new_page().insert_text((20, 50), "Hyundai Solaris")
        files = {"file": ("sample.pdf", doc.tobytes())}
    with patch.object(main.workflow, "gigachat", AsyncMock()) as model, patch.object(
        main.workflow, "analyze", return_value={"fields": {}}
    ):
        model.transcribe.side_effect = GigaChatError("Ошибка модели")
        page = api.post("/api/handwriting", files=files).json()["pages"][0]
        assert page["text"] == "Hyundai Solaris" and not page["suggestions"]
        assert "Ошибка модели" in page["warning"]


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


def test_unreadable_scan_requires_review_of_vision_draft():
    with pdf.open() as doc:
        doc.new_page()
        files = {"file": ("sample.pdf", doc.tobytes())}
    with patch.object(main.workflow, "gigachat", AsyncMock()) as model, patch.object(
        main.workflow, "analyze"
    ) as analyze, patch("app.services.pdf_parser._ocr", side_effect=PDFParseError("No OCR")):
        model.transcribe.return_value = "Скан"
        draft = api.post("/api/handwriting", files=files).json()
        analyze.assert_not_awaited()
        assert draft["baseline"] is None
        assert draft["pages"][0]["text"] == "Скан" and not draft["pages"][0]["has_base"]
        assert model.transcribe.await_args.kwargs["original"] == ""


def test_claim_vehicle_requires_unambiguous_label_and_keeps_model_verbatim():
    text = ("Сообщаю о повреждении/хищении ТС (ДО)\nHyundai Solaris VIN XTA2106\n"
            "(марка, модель автомобиля)\nВторой участник BMW")
    assert _claim_vehicle(["", text], []) == [
        {"value": "Hyundai Solaris", "quote": "Hyundai Solaris VIN XTA2106", "pages": [2]}]
    assert not _claim_vehicle([text, text.replace("Hyundai", "Other")], [])
    assert not _claim_vehicle([text], [1])
    assert not _claim_vehicle([text.split("\n", 1)[1]], [])


@pytest.mark.parametrize("fmt", ["JPEG", "PNG"])
def test_photo_review(fmt):
    data = io.BytesIO()
    Image.new("RGB", (240, 150), "white").save(data, fmt)
    files = {"file": ("policy." + fmt.lower(), data.getvalue())}
    with patch.object(main.workflow, "gigachat", AsyncMock()) as model:
        model.transcribe.return_value = "Учебный полис"
        assert api.post("/api/handwriting", files=files).json()["pages"][0]["number"] == 1
        assert api.post("/api/analyze", files=files).status_code == 422
        with patch.object(main.workflow, "analyze", return_value={"fields": {}}) as analyze:
            result = api.post("/api/analyze", files=files, data={"transcript": '{"1":"КАСКО"}'})
            assert result.status_code == 200
            assert "Угон" in str(result.json()["presets"])
            analyze.assert_awaited_once_with(["КАСКО"], "policy." + fmt.lower())
        assert api.post("/api/handwriting", files={"file": ("bad.png", b"bad")}).status_code == 422
        model.transcribe.assert_awaited_once()


@pytest.mark.parametrize("failure", ["none", "inference", "delete"])
def test_image_attachment_and_cleanup(failure):
    client = GigaChatClient()
    paths = []

    def respond(request):
        path = request.url.path
        paths.append(path)
        if path.endswith("/files"):
            assert b"page.jpg" in request.content
            return httpx.Response(200, json={"id": "test-img"})
        if path.endswith("/delete"):
            return httpx.Response(500 if failure == "delete" else 200, json={})
        assert json.loads(request.content)["messages"][1]["attachments"] == ["test-img"]
        return httpx.Response(400 if failure == "inference" else 200,
                              json={"choices": [{"message": {"content": "Страхование"}}]})

    with patch.object(client, "_get_access_token", return_value="token"), patch.object(
        client, "_create_http_client", side_effect=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    ):
        if failure == "none":
            assert asyncio.run(client.transcribe(b"sample")) == "Страхование"
        else:
            with pytest.raises(GigaChatError):
                asyncio.run(client.transcribe(b"sample"))
    assert paths[-1].endswith("/files/test-img/delete")
