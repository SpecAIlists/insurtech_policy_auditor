"""Opt-in UI regression test. Serve the real page in Chromium without network or model calls."""
import os
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from app.config import BASE_DIR
from app.main import app
from app.services.simulations import default_scenario_items


@pytest.mark.skipif(os.getenv("RUN_BROWSER_TEST") != "1", reason="requires Playwright and Chrome")
def test_policy_switching_and_all_scenario_buttons():
    from playwright.sync_api import expect, sync_playwright

    client = TestClient(app)
    calls = []
    errors = []
    documents = []
    pairs = []
    uploads = []

    def serve(route):
        path = urlparse(route.request.url).path
        if path == "/api/health":
            return route.fulfill(json={"gigachat_available": True})
        if path == "/api/handwriting":
            return route.fulfill(json={"pages": [
                {"number": 1, "text": "Лимит 15500", "has_base": True, "suggestions": "ВАЗ 2106\nПометка",
                 "notes": [{"text": "ВАЗ 2106", "suggestion": True, "box": None},
                           {"text": "Пометка", "suggestion": True, "source": "estimate",
                            "box": [.65, .86, .9, .92]},
                           {"text": "Лимит 15500", "suggestion": False, "source": "pdf",
                            "box": [.1, .2, .5, .25]}]},
                {"number": 3, "text": "Hyundai Solaris", "has_base": True}],
                "baseline": {"analysis_id": "pdf", "file_name": "Исходный.pdf",
                             "fields": {"insured": {"value": "Hyundai Solaris"}}, "presets": []}})
        if path == "/api/handwriting/preview":
            return route.fulfill(content_type="image/svg+xml",
                                 body='<svg xmlns="http://www.w3.org/2000/svg" width="600" height="900"/>')
        if path.startswith("/api/analyze"):
            key = str(len(documents))
            if path == "/api/analyze":
                uploads.append(route.request.post_data_buffer)
            documents.append(path)
            return route.fulfill(json={
                "analysis_id": key, "file_name": f"Полис-{key}.pdf",
                "fields": {"premium": {"value": f"{key} руб.", "evidence": "Стр. 1"}},
                "scenarios": [{"title": f"Случай {key}", "event": f"Описание {key}"}],
                "presets": default_scenario_items(hint="ОСАГО" if key == "1" else "КАСКО"),
            })
        if path == "/api/compare":
            pairs.append(route.request.post_data_json["analysis_ids"])
            if len(pairs) == 1:
                return route.fulfill(status=503, json={"detail": "Ошибка модели"})
            return route.fulfill(json={
                "summary": "Сравнение готово", "check": "Лимиты", "warnings": [],
                "policies": [{"advice": key, "citations": ["Стр. 1"]} for key in pairs[-1]],
            })
        if path == "/api/simulate":
            payload = route.request.post_data_json
            calls.append((payload["analysis_id"], payload["event"]))
            if calls[-1] == ("0", "Сбой"):
                return route.fulfill(status=503, json={"detail": "Тайм-аут"})
            return route.fulfill(json={"result": "Ответ " + payload["analysis_id"]})
        if path == "/api/ask":
            return route.fulfill(json={"answer": "Полис " + route.request.post_data_json["analysis_id"]})
        response = client.get(path)
        route.fulfill(status=response.status_code, content_type=response.headers.get("content-type"),
                      body=response.content)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(reduced_motion="reduce")
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", serve)
        page.goto("http://testserver/")
        page.locator('[data-id="kasko-demo"]').click()
        run = page.locator("#runSimulation")
        chips = page.locator(".scenario-chip")

        def check_chips(ids, count):
            expect(chips).to_have_count(count)
            for button in chips.all():
                button.click()
                expect(page.locator("#simulationResult")).to_be_hidden()
                event = button.get_attribute("data-event")
                run.click()
                expect(run).to_be_enabled()
                assert calls[-len(ids):] == [(key, event) for key in ids]

        check_chips(["0"], 6)
        page.fill("#customEvent", "ДТП")
        expect(page.locator(".scenario-chip.active")).to_have_count(0)
        run.click()
        expect(run).to_be_enabled()
        assert calls[-1] == ("0", "ДТП")
        page.click("#addPolicy")
        page.click('[data-id="osago-demo"]')
        expect(page.locator(".compare-row")).to_have_count(15)
        page.click("#retryRecommendation")
        expect(page.locator("#recommendationText")).to_contain_text("Сравнение готово")
        page.check("#onlyDifferences")
        expect(page.locator(".compare-row")).to_have_count(1)
        check_chips(["0", "1"], 12)
        expect(page.locator("#scenarioChips")).not_to_contain_text("квартир")
        expect(page.locator("#scenarioChips")).to_contain_text("Вред пешеходу")
        page.fill("#customEvent", "Сбой")
        run.click()
        expect(page.locator("#outcome0")).to_contain_text("Тайм-аут")
        expect(page.locator("#outcome1")).to_contain_text("Ответ 1")
        page.click('[data-view="1"]')
        expect(page.locator("#resultTitle")).to_have_text("Полис-1.pdf")
        page.fill("#questionInput", "Что покрыто?")
        page.click("#askForm button")
        expect(page.locator("#answerResult")).to_contain_text("Полис 1")
        page.click('[data-view="both"]')
        assert len(pairs) == 2
        page.set_viewport_size({"width": 375, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        samples = BASE_DIR / "data" / "samples"
        page.set_input_files("#pdfInput", [samples / "osago-demo.pdf", samples / "dms-demo.pdf"])
        expect(page.locator("#pairNames")).to_contain_text("Полис-3.pdf")
        expect(run).to_be_enabled()
        assert pairs[-1] == ["2", "3"]
        expect(chips).to_have_count(7)
        page.click("#singleMode")
        page.check("#handwriting")
        page.fill("#ocrPages", "1,3")
        page.set_input_files("#pdfInput", samples / "kasko-demo.pdf")
        expect(page.locator("#reviewDialog")).to_be_visible()
        expect(page.locator("#reviewPhoto")).to_be_visible()
        marker = page.locator("#noteHighlight")
        page.get_by_role("button", name="Лимит 15500", exact=True).click()
        expect(marker).to_be_visible()
        page.click("#reviewPhoto")
        expect(marker).to_be_hidden()
        page.locator("#reviewText").click(position={"x": 30, "y": 25})
        expect(marker).to_be_visible()
        page.locator("#suggestionLines .note-link").first.click()
        expect(marker).to_be_hidden()
        expect(page.locator("#positionHint")).to_contain_text("не удалось")
        page.locator("#suggestionLines .note-link").last.click()
        expect(page.locator("#positionHint")).to_contain_text("Примерная область")
        expect(page.locator("#reviewText")).to_have_value("Лимит 15500")
        page.set_viewport_size({"width": 375, "height": 790})
        expect(marker).to_be_in_viewport()
        expect(page.locator("#reviewText")).to_be_in_viewport()
        expect(page.locator("#reviewForm [value=accept]")).to_be_in_viewport()
        assert page.locator("#reviewDialog").evaluate("el => el.scrollWidth <= el.clientWidth")
        page.set_viewport_size({"width": 1280, "height": 800})
        assert page.locator("#reviewText").bounding_box()["x"] > page.locator("#reviewPhoto").bounding_box()["x"]
        page.click("#zoomIn")
        expect(page.locator("#zoomFit")).to_have_text("125%")
        expect(marker).to_be_in_viewport()
        # Measure in a single frame while the scroll container recenters after zoom.
        image_rect, mark = marker.evaluate("""el => [
            document.getElementById('reviewPhoto').getBoundingClientRect().toJSON(),
            el.getBoundingClientRect().toJSON()
        ]""")
        assert mark["x"] == pytest.approx(image_rect["x"] + .65 * image_rect["width"], abs=1)
        assert mark["y"] == pytest.approx(image_rect["y"] + .86 * image_rect["height"], abs=1)
        page.locator("#suggestionLines button").last.click()
        expect(page.locator("#reviewText")).to_have_value("Лимит 15500\nПометка")
        page.click("#nextPage")
        expect(marker).to_be_hidden()
        expect(page.locator("#reviewNumber")).to_contain_text("Страница 3")
        expect(page.locator("#reviewText")).to_have_value("Hyundai Solaris")
        page.click("#prevPage")
        expect(page.locator("#reviewText")).to_have_value("Лимит 15500\nПометка")
        page.click("#resetText")
        expect(page.locator("#reviewText")).to_have_value("Лимит 15500")
        page.click('#reviewForm [value="cancel"]')
        expect(run).to_be_enabled()
        assert len(uploads) == 2
        page.set_input_files("#pdfInput", samples / "kasko-demo.pdf")
        page.click('#reviewForm [value="accept"]')
        expect(page.locator("#resultTitle")).to_have_text("Исходный.pdf")
        assert len(uploads) == 2
        page.set_input_files("#pdfInput", samples / "kasko-demo.pdf")
        page.fill("#reviewPages textarea", "Лимит 15000")
        page.click('#reviewForm [value="accept"]')
        expect(page.locator("#resultTitle")).to_have_text("Полис-4.pdf")
        assert b"15000" in uploads[-1] and b"15500" not in uploads[-1]
        assert b"2106" not in uploads[-1] and b"Hyundai" not in uploads[-1]
        # A tab can outlive a server restart or rollback.
        page.route("**/api/handwriting", lambda route: route.fulfill(status=404, json={"detail": "Not Found"}))
        page.set_input_files("#pdfInput", samples / "kasko-demo.pdf")
        expect(page.locator("#uploadError")).to_contain_text("Перезапустите приложение")
        expect(page.locator("#pdfInput")).to_be_enabled()
        assert len(uploads) == 3
        assert not errors
        browser.close()
