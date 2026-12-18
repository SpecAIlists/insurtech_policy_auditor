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


def test_gigachat_ignores_broken_proxy_env_by_default(monkeypatch):
    import asyncio

    monkeypatch.setenv('all_proxy', 'socks5h://:0')
    monkeypatch.delenv('GIGACHAT_TRUST_ENV', raising=False)
    get_settings.cache_clear()
    try:
        client = GigaChatClient()
        assert client.settings.gigachat_trust_env is False

        async def create_and_close():
            async with client._create_http_client() as http_client:
                assert http_client.trust_env is False

        asyncio.run(create_and_close())
    finally:
        get_settings.cache_clear()


def test_resolve_local_address_policies(monkeypatch):
    monkeypatch.setenv('GIGACHAT_LOCAL_ADDRESS', '192.168.0.14')
    monkeypatch.delenv('GIGACHAT_TRUST_ENV', raising=False)
    monkeypatch.delenv('GIGACHAT_BYPASS_VPN', raising=False)
    get_settings.cache_clear()
    try:
        client = GigaChatClient()
        assert client._resolve_local_address('https://api.giga.chat/v1/chat/completions') == '192.168.0.14'
        assert client._resolve_local_address('http://127.0.0.1:8000/v1') is None
        assert client._resolve_local_address('http://localhost:8000/v1') is None

        monkeypatch.setenv('GIGACHAT_TRUST_ENV', 'true')
        get_settings.cache_clear()
        client_proxy = GigaChatClient()
        assert client_proxy._resolve_local_address('https://api.giga.chat/v1/chat/completions') is None

        monkeypatch.delenv('GIGACHAT_TRUST_ENV', raising=False)
        monkeypatch.setenv('GIGACHAT_BYPASS_VPN', 'false')
        monkeypatch.delenv('GIGACHAT_LOCAL_ADDRESS', raising=False)
        get_settings.cache_clear()
        client_no_bypass = GigaChatClient()
        assert client_no_bypass._resolve_local_address('https://api.giga.chat/v1/chat/completions') is None
    finally:
        get_settings.cache_clear()


def test_detect_direct_ipv4_skips_virtual_interfaces(monkeypatch):
    from app.services import gigachat as gigachat_mod

    monkeypatch.setattr(gigachat_mod.sys, 'platform', 'linux')
    monkeypatch.setattr(gigachat_mod, '_has_active_vpn_interface', lambda: True)
    monkeypatch.setattr(
        gigachat_mod.subprocess,
        'check_output',
        lambda *args, **kwargs: (
            'default via 172.18.0.2 dev tun0 proto static src 172.18.0.1 metric 50\n'
            'default via 172.17.0.1 dev docker0 src 172.17.0.1 metric 80\n'
            'default via 192.168.0.1 dev eno1 proto dhcp src 192.168.0.14 metric 100\n'
        ),
    )
    assert gigachat_mod._detect_direct_ipv4() == '192.168.0.14'


def test_create_http_client_with_local_address_preserves_tls_and_trust_env(monkeypatch):
    import asyncio
    import httpx

    monkeypatch.setenv('GIGACHAT_LOCAL_ADDRESS', '127.0.0.1')
    monkeypatch.delenv('GIGACHAT_TRUST_ENV', raising=False)
    get_settings.cache_clear()
    try:
        client = GigaChatClient()

        async def create_and_check():
            async with client._create_http_client(target_url='https://api.giga.chat/v1/models') as http_client:
                assert http_client.trust_env is False
                assert isinstance(http_client._transport, httpx.AsyncHTTPTransport)
                ssl_ctx = http_client._transport._pool._ssl_context
                assert isinstance(ssl_ctx, ssl.SSLContext)
                assert ssl_ctx.verify_mode == ssl.CERT_REQUIRED

        asyncio.run(create_and_check())
    finally:
        get_settings.cache_clear()


def test_complete_once_retries_429_with_timeout_within_budget(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from app.services import gigachat as gigachat_mod

    client = GigaChatClient()

    async def fake_token(timeout_seconds=None):
        return 'test-token'

    monkeypatch.setattr(client, '_get_access_token', fake_token)
    monkeypatch.setattr(gigachat_mod.asyncio, 'sleep', AsyncMock())

    resp_429 = MagicMock(status_code=429, is_error=True, headers={'Retry-After': '0'})
    resp_200 = MagicMock(status_code=200, is_error=False, headers={})
    resp_200.json.return_value = {
        'choices': [{'message': {'content': 'OK'}, 'finish_reason': 'stop'}]
    }

    mock_http = AsyncMock()
    mock_http.__aenter__.return_value = mock_http
    mock_http.post.side_effect = [resp_429, resp_200]
    monkeypatch.setattr(client, '_create_http_client', lambda **kwargs: mock_http)

    result = asyncio.run(client._complete_once('ping', 0, 8, timeout_seconds=10.0))
    assert result == 'OK'
    assert mock_http.post.call_count == 2
