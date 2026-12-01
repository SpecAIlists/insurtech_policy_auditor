import asyncio
from types import SimpleNamespace

from app import main


def test_startup_probe_warns_and_enables_fallback_without_key(monkeypatch):
    monkeypatch.setattr(main, 'llm_client', SimpleNamespace(configured=False))
    asyncio.run(main.probe_gigachat_on_startup())
    assert main.app.state.gigachat_probe['status'] == 'not_configured'
    assert main.app.state.gigachat_probe['available'] is False


def test_startup_probe_reports_success_when_api_responds(monkeypatch):
    class FakeClient:
        configured = True

        async def probe(self):
            return 'OK'

    monkeypatch.setattr(main, 'llm_client', FakeClient())
    asyncio.run(main.probe_gigachat_on_startup())
    assert main.app.state.gigachat_probe['status'] == 'available'
    assert main.app.state.gigachat_probe['available'] is True
    assert main.app.state.gigachat_probe['reply'] == 'OK'


def test_startup_probe_reports_api_failure_and_keeps_app_available(monkeypatch):
    class FakeClient:
        configured = True

        async def probe(self):
            raise RuntimeError('connection refused')

    monkeypatch.setattr(main, 'llm_client', FakeClient())
    asyncio.run(main.probe_gigachat_on_startup())
    assert main.app.state.gigachat_probe['status'] == 'unavailable'
    assert main.app.state.gigachat_probe['available'] is False
    assert 'connection refused' in main.app.state.gigachat_probe['message']
