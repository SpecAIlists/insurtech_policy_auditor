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
        expect(page.locator(".policy-slot")).to_have_count(1)
        expect(page.locator("#addPolicySlot")).to_be_visible()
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
        expect(page.locator(".policy-slot")).to_have_count(2)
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
        page.click('[data-view="all"]')
        assert len(pairs) == 2

        # Add 3rd policy via the "+" button
        page.click("#addPolicySlot")
        expect(page.locator(".policy-slot")).to_have_count(3)
        expect(page.locator("#addPolicySlot")).to_be_hidden()
        page.click('[data-id="dms-demo"]')
        expect(page.locator("#pairNames")).to_contain_text("Полис-2.pdf")
        expect(page.locator("#addPolicy")).to_be_hidden()
        assert pairs[-1] == ["0", "1", "2"]
        page.click('[data-view="2"]')
        expect(page.locator("#resultTitle")).to_have_text("Полис-2.pdf")
        page.click('[data-view="all"]')

        # Remove 3rd policy and verify "+" reappears
        page.locator(".policy-slot-remove").last.click()
        expect(page.locator(".policy-slot")).to_have_count(2)
        expect(page.locator("#addPolicySlot")).to_be_visible()

        page.set_viewport_size({"width": 375, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        samples = BASE_DIR / "data" / "samples"
        page.set_input_files("#pdfInput", [samples / "osago-demo.pdf", samples / "dms-demo.pdf", samples / "kasko-demo.pdf"])
        expect(page.locator("#pairNames")).to_contain_text("Полис-5.pdf")
        expect(run).to_be_enabled()
        assert pairs[-1] == ["3", "4", "5"]
        assert not errors
        browser.close()
