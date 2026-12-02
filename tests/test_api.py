from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_and_metrics_endpoints():
    health = client.get('/api/health')
    assert health.status_code == 200
    assert health.json()['status'] == 'ok'
    metrics = client.get('/api/metrics')
    assert metrics.status_code == 200
    assert metrics.json()['extraction_precision'] >= 0.85


def test_sample_analyze_and_simulation():
    response = client.post('/api/analyze/sample/kasko-demo')
    assert response.status_code == 200
    data = response.json()
    assert data['analysis_id']
    assert data['ai_warning'] or data['ai_enabled']
    assert data['fields']['policy_number']['value'] == 'DEMO-KASKO-2026-002'
    simulation = client.post('/api/simulate', json={
        'analysis_id': data['analysis_id'],
        'event': 'Автомобиль повреждён в ДТП',
    })
    assert simulation.status_code == 200
    assert simulation.json()['status'] == 'предварительно покрывается'
    if not simulation.json().get('ai_enabled'):
        assert simulation.json().get('ai_warning')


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


def test_uploaded_sample_pdf_is_parsed_without_echoing_full_document():
    from pathlib import Path
    sample = Path(__file__).resolve().parents[1] / 'data' / 'samples' / 'osago-demo.pdf'
    with sample.open('rb') as handle:
        response = client.post('/api/analyze', files={'file': ('my-policy.pdf', handle, 'application/pdf')})
    assert response.status_code == 200
    data = response.json()
    assert data['fields']['policy_number']['value'] == 'DEMO-OSAGO-2026-001'
    assert 'policy_text' not in data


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
