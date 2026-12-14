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
from app.services.gigachat import GigaChatClient, GigaChatError
from app.services.handwriting import page_numbers
from app.services.pdf_parser import PDFParseError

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

    with patch.object(main.workflow, "gigachat", AsyncMock()) as model:
        model.transcribe.return_value = "Сумма 1500"
        draft = api.post("/api/handwriting", files=files, data={"pages": "2"})
        assert draft.json() == {"pages": [{"number": 2, "text": "Сумма 1500"}]}
        model.transcribe.assert_awaited_once()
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
