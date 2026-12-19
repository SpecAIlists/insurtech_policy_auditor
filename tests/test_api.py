from fastapi.testclient import TestClient

from app.main import app, workflow
from unittest.mock import patch, AsyncMock
import json

client = TestClient(app)


def test_health_and_metrics_endpoints():
    health = client.get('/api/health')
    assert health.status_code == 200
    assert health.json()['status'] == 'ok'
    with patch.object(workflow, 'gigachat', configured=False):
        assert client.get('/api/metrics').status_code == 503


def test_sample_uses_offline_mocks_while_upload_uses_gigachat():
    from app.config import BASE_DIR
    seen = []
    number = "DEMO-KASKO-2026-002"

    async def complete(prompt, **kwargs):
        if "ТЕКСТ ПОЛИСА:" in prompt:
            seen.append(prompt)
            return json.dumps({"items": [{"key": "policy_number", "value": number, "quote": number}]})
        return "Пояснение"

    with patch.object(workflow, "gigachat", configured=False):
        sample_res = client.post('/api/analyze/sample/kasko-demo')
    assert sample_res.status_code == 200
    sample_data = sample_res.json()
    assert sample_data['is_mock'] is True
    assert sample_data['fields']['policy_number']['value'] == number
    assert 'pages' not in sample_data
    assert 'policy_text' not in sample_data

    model = AsyncMock()
    model.complete.side_effect = complete
    with patch.object(workflow, "gigachat", model):
        blob = (BASE_DIR / 'data/samples/kasko-demo.pdf').read_bytes()
        upload_res = client.post('/api/analyze', files={'file': ('my-policy.pdf', blob, 'application/pdf')})
    assert upload_res.status_code == 200
    assert len(seen) >= 1
    assert upload_res.json()['fields']['policy_number']['value'] == number
    assert 'pages' not in upload_res.json()
    assert 'policy_text' not in upload_res.json()


def test_sample_download_is_pdf():
    response = client.get('/api/samples/dms-demo/download')
    assert response.status_code == 200
    assert response.content.startswith(b'%PDF')


def test_homepage_renders_sample_choices():
    response = client.get('/')
    assert response.status_code == 200
    assert 'КАСКО · автомобиль' in response.text
    assert 'aiWarning' in response.text
    assert 'GigaChat API' not in response.text
    assert 'Важно помнить' not in response.text
    assert 'МЕТРИКИ' not in response.text
    assert 'ТЕХНОЛОГИЧЕСКИЙ СТЕК' not in response.text
    assert 'id="results" hidden' in response.text


def test_health_exposes_startup_gigachat_probe_state():
    health = client.get('/api/health').json()
    assert 'gigachat_available' in health
    assert 'gigachat_probe' in health
    assert health['gigachat_probe']['status'] in {'not_checked', 'not_configured', 'unavailable', 'available'}


def test_sample_cards_are_clickable_actions_and_downloads_are_separate():
    page = client.get('/').text
    assert 'sample-card-main analyze-sample' in page
    assert 'aria-label="Разобрать учебный полис ОСАГО"' in page
    assert 'Скачать PDF' in page


def test_homepage_and_assets_include_visible_loading_spinner_and_dynamic_scenarios():
    from app.config import BASE_DIR
    page = client.get('/').text
    assert 'upload-spinner' in page
    assert page.index('id="analysisLoading"') < page.index('id="sampleGrid"')
    css = (BASE_DIR / 'app/static/style.css').read_text(encoding='utf-8')
    assert '.upload-spinner' in css
    assert 'border-top-color: #087a61 !important' in css
    js = (BASE_DIR / 'app/static/app.js').read_text(encoding='utf-8')
    assert 'scenario-chip-title' in js
    assert "['ДТП','Угон'" not in js


def test_analyze_returns_gigachat_generated_scenarios():
    from app.config import BASE_DIR
    number = "DEMO-DMS-2026-003"
    generated = [
        {"title": "Плановая стоматология", "event": "Застрахованному требуется лечение кариеса без экстренных показаний."},
        {"title": "Вызов врача на дом", "event": "Застрахованный вызвал терапевта на дом при высокой температуре."},
    ]

    async def complete(prompt, **kwargs):
        if "ТЕКСТ ПОЛИСА:" in prompt:
            return json.dumps({"items": [{"key": "policy_number", "value": number, "quote": number}]})
        if "УСЛОВИЯ ПОЛИСА:" in prompt:
            return json.dumps({"scenarios": generated})
        return "Пояснение"

    model = AsyncMock()
    model.configured = True
    model.complete.side_effect = complete
    blob = (BASE_DIR / 'data/samples/dms-demo.pdf').read_bytes()
    with patch.object(workflow, "gigachat", model):
        response = client.post('/api/analyze', files={'file': ('dms.pdf', blob, 'application/pdf')})
    assert response.status_code == 200
    assert response.json()['scenarios'] == generated


def test_handwriting_removed_and_only_pdf_accepted():
    page = client.get('/').text
    assert 'id="policyMenu"' in page
    assert 'id="addPolicySlot"' in page
    assert 'accept="application/pdf,.pdf"' in page
    for forbidden in ('id="handwriting"', 'id="reviewDialog"', 'id="ocrPages"', 'JPG или PNG'):
        assert forbidden not in page

    assert client.post('/api/handwriting').status_code == 404
    assert client.post('/api/handwriting/preview').status_code == 404

    for ext, mime in (('jpg', 'image/jpeg'), ('png', 'image/png')):
        res = client.post('/api/analyze', files={'file': (f'photo.{ext}', b'fake-image', mime)})
        assert res.status_code == 400


def test_exclusions_panel_has_desktop_padding_and_box_shadow_outline():
    from app.config import BASE_DIR

    page = client.get('/').text
    assert 'style.css?v=20261218-5' in page
    assert 'app.js?v=20261218-5' in page

    css = (BASE_DIR / 'app/static/style.css').read_text(encoding='utf-8')
    assert '.summary-panel, .exclusions-panel, .fields-panel, .audit-panel, .simulation-panel, .qa-panel { padding: 28px 32px; }' in css
    assert 'box-shadow: inset 4px 0 0 #c9722d' in css
