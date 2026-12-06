"""Official Google Gemini generateContent REST adapter."""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from mpcore.credentials import CredentialBroker, SecretRef, SecretValue
from mpcore.http_guard import EgressPolicy, ResolverFn, create_pinned_transport, resolve_egress_url

_HOST = "generativelanguage.googleapis.com"
_POLICY = EgressPolicy(allowed_hosts=frozenset({_HOST}), allowed_schemes=frozenset({"https"}))


def _generate(
    transport: httpx.BaseTransport, url: str, request: Mapping[str, Any], secret: SecretValue,
    auth: Literal["api_key", "oauth"],
) -> tuple[dict[str, Any] | None, str | None]:
    raw = secret.reveal()
    if not raw or any(not 33 <= ord(char) <= 126 for char in raw):
        raise ValueError("Gemini credential is not a valid HTTP header token.")
    headers = {"x-goog-api-key": raw} if auth == "api_key" else {"Authorization": f"Bearer {raw}"}
    try:
        with httpx.Client(transport=transport, trust_env=False, timeout=30.0) as client:
            response = client.post(url, json=dict(request), headers=headers, follow_redirects=False)
            if not response.is_success:
                return None, f"Gemini request failed (HTTP {response.status_code})."
            payload = response.json()
    except (httpx.HTTPError, ValueError, TypeError):
        return None, "Gemini transport or response decoding failed."
    if not isinstance(payload, dict):
        return None, "Gemini response must be a JSON object."
    return payload, None


class OfficialGeminiClient:
    """Send broker-resolved API key or OAuth credentials only to official Gemini HTTPS."""

    def __init__(
        self, secret_ref: SecretRef, credential_broker: CredentialBroker, *,
        base_url: str = f"https://{_HOST}/v1beta", transport: httpx.BaseTransport | None = None,
        resolver: ResolverFn | None = None, auth: Literal["api_key", "oauth"] = "api_key",
    ) -> None:
        if auth not in ("api_key", "oauth"):
            raise ValueError("Unsupported Gemini authorization mode.")
        self._secret_ref = (
            secret_ref if secret_ref.source == "env" else secret_ref.model_copy(update={"require_mode_0600": True})
        )
        self._broker = credential_broker
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._resolver = resolver
        self._auth = auth

    def generate_content(self, model: str, request: Mapping[str, Any]) -> dict[str, Any]:
        """Submit generateContent with no redirects and redacted failure diagnostics."""
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", model):
            raise ValueError("Expected a bare Gemini model identifier.")
        base = urlsplit(self._base_url)
        if (base.netloc.lower() not in (_HOST, f"{_HOST}:443") or base.path not in ("/v1", "/v1beta")
                or "?" in self._base_url or "#" in self._base_url):
            raise ValueError("Expected an official Gemini API base URL.")
        url = f"{self._base_url}/models/{model}:generateContent"
        approved = resolve_egress_url(url, policy=_POLICY, resolver=self._resolver)
        if not approved.allowed:
            raise ValueError("Gemini URL rejected by the official egress policy.")
        secret = self._broker.resolve(self._secret_ref)
        if secret is None:
            raise PermissionError("Gemini credential is not configured.")
        transport = self._transport if self._transport is not None else create_pinned_transport(approved)
        payload, failure = _generate(transport, approved.url, request, secret, self._auth)
        if payload is None:
            raise RuntimeError(failure)
        return payload
