from pathlib import Path
import ssl

from app.config import get_settings
from app.services.gigachat import GigaChatClient


def test_default_port_and_bundled_ministry_ca():
    settings = get_settings()
    assert settings.app_port == 8767
    assert settings.gigachat_model == 'GigaChat-3-Pro'
    assert Path(settings.gigachat_ca_bundle_file).is_file()


def test_gigachat_tls_context_adds_ca_without_disabling_verification():
    client = GigaChatClient()
    verify = client._get_ssl_verify()
    assert isinstance(verify, ssl.SSLContext)
    assert verify.verify_mode == ssl.CERT_REQUIRED
    assert verify.check_hostname is True


def test_probe_sends_a_minimal_completion_request():
    import asyncio

    client = GigaChatClient()
    captured = {}

    async def fake_complete(prompt, temperature=0.2, max_tokens=1300, timeout_seconds=None):
        captured.update({
            'prompt': prompt,
            'temperature': temperature,
            'max_tokens': max_tokens,
            'timeout_seconds': timeout_seconds,
        })
        return 'OK'

    client.complete = fake_complete
    assert asyncio.run(client.probe()) == 'OK'
    assert captured['max_tokens'] == 8
    assert captured['temperature'] == 0
    assert captured['timeout_seconds'] <= 10
