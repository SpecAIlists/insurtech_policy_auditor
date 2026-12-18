from __future__ import annotations

import asyncio
import ipaddress
import os
import ssl
import subprocess
import sys
import time
import uuid
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import get_settings

_VPN_IFACE_PREFIXES = ("tun", "utun", "wg", "ppp", "tailscale", "sing", "happ", "warp")
_VIRTUAL_IFACE_PREFIXES = _VPN_IFACE_PREFIXES + ("lo", "docker", "br-", "veth", "virbr")
_RETRYABLE_STATUS_CODES = {429, 502, 503, 504}
_LOCAL_ADDRESS_CACHE_TTL_SECONDS = 30.0


def _has_active_vpn_interface() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    try:
        ifaces = os.listdir("/sys/class/net")
    except OSError:
        return False
    return any(iface.startswith(_VPN_IFACE_PREFIXES) for iface in ifaces)


def _detect_direct_ipv4() -> str | None:
    if not sys.platform.startswith("linux") or not _has_active_vpn_interface():
        return None
    try:
        out = subprocess.check_output(
            ["ip", "-4", "route", "show", "table", "main", "default"],
            text=True,
            timeout=1.5,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return None

    for line in out.splitlines():
        parts = line.split()
        if "dev" not in parts or "src" not in parts:
            continue
        dev_idx = parts.index("dev")
        src_idx = parts.index("src")
        if dev_idx + 1 >= len(parts) or src_idx + 1 >= len(parts):
            continue
        iface = parts[dev_idx + 1]
        ip_str = parts[src_idx + 1]
        if iface.startswith(_VIRTUAL_IFACE_PREFIXES):
            continue
        try:
            addr = ipaddress.IPv4Address(ip_str)
        except ValueError:
            continue
        if addr.is_loopback or addr.is_link_local:
            continue
        return ip_str
    return None


def _is_loopback_url(url: str | None) -> bool:
    if not url:
        return False
    hostname = (urlparse(url).hostname or "").lower()
    return hostname in {"localhost", "::1"} or hostname.startswith("127.")


class GigaChatError(RuntimeError):
    pass


class FragmentFiltered(GigaChatError):
    """Provider explicitly declined this fragment."""


class GigaChatClient:
    """Small REST client using the official GigaChat OAuth + chat completions API."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self._access_token = ""
        self._token_expires_at = 0.0
        self._lock = asyncio.Lock()
        self._ssl_context: ssl.SSLContext | bool | None = None
        self._cached_local_address: str | None = None
        self._local_address_checked_at: float = 0.0

    def _get_ssl_verify(self) -> ssl.SSLContext | bool:
        if not self.settings.gigachat_verify_ssl:
            return False
        if self._ssl_context is None:
            # Preserve the default system/public CA store and add the supplied Russian root CA.
            context = ssl.create_default_context()
            ca_file = self.settings.gigachat_ca_bundle_file
            if ca_file:
                try:
                    context.load_verify_locations(cafile=ca_file)
                except (OSError, ssl.SSLError) as exc:
                    raise GigaChatError(
                        f"Не удалось загрузить корневой сертификат GigaChat '{ca_file}': {exc}"
                    ) from exc
            self._ssl_context = context
        return self._ssl_context

    def _resolve_local_address(self, target_url: str | None = None) -> str | None:
        if self.settings.gigachat_trust_env:
            return None
        if _is_loopback_url(target_url):
            return None
        if self.settings.gigachat_local_address:
            return self.settings.gigachat_local_address
        if not self.settings.gigachat_bypass_vpn:
            return None
        now = time.monotonic()
        if now - self._local_address_checked_at >= _LOCAL_ADDRESS_CACHE_TTL_SECONDS:
            self._cached_local_address = _detect_direct_ipv4()
            self._local_address_checked_at = now
        return self._cached_local_address

    def _create_http_client(
        self,
        timeout_seconds: float | None = None,
        target_url: str | None = None,
    ) -> httpx.AsyncClient:
        """Create an AsyncClient using the configured TLS context, VPN bypass, and proxy policy."""
        request_timeout = timeout_seconds or self.settings.model_timeout_seconds
        verify = self._get_ssl_verify()
        local_address = self._resolve_local_address(target_url=target_url)
        if local_address:
            transport = httpx.AsyncHTTPTransport(verify=verify, local_address=local_address)
            return httpx.AsyncClient(
                timeout=request_timeout,
                transport=transport,
                trust_env=self.settings.gigachat_trust_env,
            )
        return httpx.AsyncClient(
            timeout=request_timeout,
            verify=verify,
            trust_env=self.settings.gigachat_trust_env,
        )

    async def _post_with_retry(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        timeout_seconds: float | None = None,
        max_retries: int = 2,
        **request_kwargs: Any,
    ) -> httpx.Response:
        deadline = (time.monotonic() + timeout_seconds) if timeout_seconds is not None else None
        response = await client.post(url, **request_kwargs)
        for attempt in range(max_retries):
            if response.status_code not in _RETRYABLE_STATUS_CODES:
                break
            delay = response.headers.get("Retry-After", "")
            wait_seconds = min(8.0, float(delay)) if delay.isdecimal() else (attempt + 1) * 1.5
            if deadline is not None:
                wait_seconds = min(2.0, wait_seconds)
                if deadline - time.monotonic() <= wait_seconds + 1.5:
                    break
            await asyncio.sleep(wait_seconds)
            response = await client.post(url, **request_kwargs)
        return response

    @property
    def configured(self) -> bool:
        return bool(self.settings.gigachat_api_key)

    async def _get_access_token(self, timeout_seconds: float | None = None) -> str:
        async with self._lock:
            if self._access_token and time.time() < self._token_expires_at - 60:
                return self._access_token
            if not self.configured:
                raise GigaChatError("GIGACHAT_API_KEY не задан в .env")

            key = self.settings.gigachat_api_key
            authorization = key if key.lower().startswith('basic ') else f"Basic {key}"
            headers = {
                "Authorization": authorization,
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
                "RqUID": str(uuid.uuid4()),
            }
            data = {"scope": self.settings.gigachat_scope}
            async with self._create_http_client(
                timeout_seconds=timeout_seconds,
                target_url=self.settings.gigachat_oauth_url,
            ) as client:
                response = await self._post_with_retry(
                    client,
                    self.settings.gigachat_oauth_url,
                    headers=headers,
                    data=data,
                    timeout_seconds=timeout_seconds,
                    max_retries=1,
                )
                if response.is_error:
                    raise GigaChatError(f"GigaChat OAuth вернул {response.status_code}. Проверьте ключ и GIGACHAT_SCOPE.")
                body = response.json()
            token = body.get('access_token')
            if not token:
                raise GigaChatError("GigaChat OAuth не вернул access_token")
            self._access_token = token
            expires_at = body.get('expires_at')
            # GigaChat may return a Unix timestamp in milliseconds or seconds.
            if isinstance(expires_at, (int, float)):
                expiry = float(expires_at) / 1000 if expires_at > 10_000_000_000 else float(expires_at)
                self._token_expires_at = expiry
            else:
                self._token_expires_at = time.time() + 25 * 60
            return token

    async def complete(
        self,
        prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 1300,
        timeout_seconds: float | None = None,
    ) -> str:
        # A transient network failure should not discard a whole analysis.
        # Explicit timeouts (the startup probe) must still be respected.
        try:
            return await self._complete_once(prompt, temperature, max_tokens, timeout_seconds)
        except (httpx.TimeoutException, httpx.NetworkError):
            if timeout_seconds is not None:
                raise
            self._local_address_checked_at = 0.0
            return await self._complete_once(prompt, temperature, max_tokens, timeout_seconds)

    async def _complete_once(self, prompt, temperature, max_tokens, timeout_seconds) -> str:
        token = await self._get_access_token(timeout_seconds=timeout_seconds)
        body: dict[str, Any] = {
            "model": self.settings.gigachat_model,
            "messages": [
                {"role": "system", "content": (
                    "Ты помощник по чтению страховых документов. Опирайся только на переданный текст и источники. "
                    "Не придумывай условия. Разделяй найденное в полисе и общие сведения. "
                    "При отсутствии данных говори об этом. Это не юридическое заключение. Отвечай по-русски."
                )},
                {"role": "user", "content": prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        url = f"{self.settings.gigachat_api_base}/chat/completions"
        async with self._create_http_client(timeout_seconds=timeout_seconds, target_url=url) as client:
            response = await self._post_with_retry(
                client,
                url,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=body,
                timeout_seconds=timeout_seconds,
                max_retries=2 if timeout_seconds is not None else 3,
            )
            if response.is_error:
                raise GigaChatError(f"GigaChat API вернул {response.status_code}. Проверьте доступ к выбранной модели.")
            payload = response.json()
        try:
            choice = payload['choices'][0]
            if choice.get("finish_reason") in {"blacklist", "content_filter"}:
                raise FragmentFiltered("GigaChat не обработал этот фрагмент документа.")
            content = choice['message']['content']
            if not isinstance(content, str) or not content.strip():
                raise GigaChatError("GigaChat вернул пустой ответ. Повторите запрос.")
            return content.strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise GigaChatError("Неожиданный формат ответа GigaChat") from exc

    async def probe(self) -> str:
        """Send a minimal real completion request to verify OAuth and the chat API."""
        timeout = min(
            self.settings.model_timeout_seconds,
            getattr(self.settings, "gigachat_probe_timeout_seconds", 10.0),
        )
        response = await self.complete(
            "Это проверка доступности сервиса. Ответь одним словом: OK.",
            temperature=0,
            max_tokens=8,
            timeout_seconds=timeout,
        )
        if not response.strip():
            raise GigaChatError("GigaChat API вернул пустой ответ на пробный запрос")
        return response

    async def embed(self, texts: list[str], timeout_seconds: float | None = None) -> list[list[float]]:
        """Compute embeddings via GigaChat /embeddings API."""
        if not texts:
            return []
        token = await self._get_access_token(timeout_seconds=timeout_seconds)
        body: dict[str, Any] = {
            "model": self.settings.gigachat_embeddings_model,
            "input": texts,
        }
        url = f"{self.settings.gigachat_api_base}/embeddings"
        async with self._create_http_client(timeout_seconds=timeout_seconds, target_url=url) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=body,
            )
            if response.is_error:
                raise GigaChatError(
                    f"GigaChat Embeddings API вернул {response.status_code}. Проверьте доступ к модели эмбеддингов."
                )
            payload = response.json()
        try:
            items = sorted(payload["data"], key=lambda item: item.get("index", 0))
            vectors = [list(map(float, item["embedding"])) for item in items]
            if len(vectors) != len(texts):
                raise ValueError("embedding count mismatch")
            return vectors
        except (KeyError, TypeError, ValueError) as exc:
            raise GigaChatError("Неожиданный формат ответа GigaChat Embeddings API") from exc
