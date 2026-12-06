from __future__ import annotations

import io
import socket
import ssl

import httpx
import pytest

from mpcore.credentials import CredentialBroker, SecretRef
from gemini_tui.gemini import OfficialGeminiClient

_PUBLIC = "8.8.8.8"

def _gemini_ref():
    return SecretRef(name="test", source="env", location="TEST_GEMINI_CREDENTIAL")


@pytest.mark.parametrize(("auth", "header", "value"), [
    ("api_key", "x-goog-api-key", "mock-credential"),
    ("oauth", "authorization", "Bearer mock-credential"),
])
def test_gemini_uses_official_endpoint_and_broker_header(auth, header, value):
    broker = CredentialBroker(env={"TEST_GEMINI_CREDENTIAL": "mock-credential"})

    def respond(request):
        assert request.method == "POST"
        assert request.url == "https://generativelanguage.googleapis.com/v1beta/models/gemini-demo:generateContent"
        assert request.headers[header] == value
        assert "mock-credential" not in str(request.url)
        assert request.content == b'{"contents":[]}'
        return httpx.Response(200, json={"candidates": []})

    client = OfficialGeminiClient(_gemini_ref(), broker, auth=auth, transport=httpx.MockTransport(respond), resolver=lambda _: [_PUBLIC])
    assert client.generate_content("gemini-demo", {"contents": []}) == {"candidates": []}


@pytest.mark.parametrize(("base", "address"), [
    ("http://generativelanguage.googleapis.com/v1beta", _PUBLIC),
    ("https://generativelanguage.googleapis.com.example.invalid/v1beta", _PUBLIC),
    ("https://generativelanguage.googleapis.com:8080/v1beta", _PUBLIC),
    ("https://generativelanguage.googleapis.com/v1beta", "127.0.0.1"),
])
def test_gemini_rejects_off_origin_or_private_dns_before_reading_secret(base, address):
    class UnusedBroker(CredentialBroker):
        def resolve(self, ref):
            pytest.fail("Rejected endpoint must not resolve credentials")

    client = OfficialGeminiClient(_gemini_ref(), UnusedBroker(), base_url=base, resolver=lambda _: [address])
    with pytest.raises(ValueError):
        client.generate_content("gemini-demo", {"contents": []})


def test_gemini_refuses_redirect_with_redacted_diagnostic():
    requests = []

    def respond(request):
        requests.append(request.url.host)
        return httpx.Response(307, headers={"Location": "https://example.invalid/"}, text="mock-credential")

    broker = CredentialBroker(env={"TEST_GEMINI_CREDENTIAL": "mock-credential"})
    client = OfficialGeminiClient(_gemini_ref(), broker, transport=httpx.MockTransport(respond), resolver=lambda _: [_PUBLIC])
    with pytest.raises(RuntimeError, match="HTTP 307") as error:
        client.generate_content("gemini-demo", {})
    assert "mock-credential" not in str(error.value)
    assert requests == ["generativelanguage.googleapis.com"]

@pytest.mark.parametrize("failure", ["transport", "json"])
def test_gemini_failure_does_not_retain_credential_bearing_exception(failure):
    def respond(request):
        assert request.headers["x-goog-api-key"] == "mock-credential"
        if failure == "transport":
            raise httpx.ReadError("private transport failure", request=request)
        return httpx.Response(200, content=b"mock-credential")

    broker = CredentialBroker(env={"TEST_GEMINI_CREDENTIAL": "mock-credential"})
    client = OfficialGeminiClient(_gemini_ref(), broker, transport=httpx.MockTransport(respond), resolver=lambda _: [_PUBLIC])
    with pytest.raises(RuntimeError, match="transport or response decoding") as error:
        client.generate_content("gemini-demo", {})
    assert error.value.__cause__ is None and error.value.__context__ is None
    assert "mock-credential" not in str(error.value)


@pytest.mark.parametrize(("source", "contents", "key"), [
    ("plain_file", "mock-credential", None),
    ("dotenv_key", "key=mock-credential", "key"),
    ("json_field", '{"key": "mock-credential"}', "key"),
])
def test_gemini_requires_mode_0600_for_all_file_secret_sources(tmp_path, source, contents, key):
    path = tmp_path / "credential"
    path.write_text(contents)
    path.chmod(0o644)
    ref = SecretRef(name="test", source=source, location=str(path), key=key)
    calls = []

    def respond(request):
        calls.append(request.headers["x-goog-api-key"])
        return httpx.Response(200, json={})

    client = OfficialGeminiClient(ref, CredentialBroker(), transport=httpx.MockTransport(respond), resolver=lambda _: [_PUBLIC])
    with pytest.raises(PermissionError, match="expected 0o600"):
        client.generate_content("gemini-demo", {})
    assert calls == []
    path.chmod(0o600)
    assert client.generate_content("gemini-demo", {}) == {}
    assert calls == ["mock-credential"]



def test_default_transport_dials_only_validated_ip_and_keeps_tls_identity(monkeypatch):
    expected = "generativelanguage.googleapis.com"
    body = b'{"candidates":[]}'
    dns_queries, dials, tls_names = [], [], []
    sent = bytearray()
    raw = io.BytesIO(
        b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: "
        + str(len(body)).encode() + b"\r\n\r\n" + body
    )

    def resolve(host, port, **kwargs):
        assert host == expected
        dns_queries.append(host)
        ip = _PUBLIC if len(dns_queries) == 1 else "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 0))]

    class Wire:
        def settimeout(self, timeout):
            pass
        def setsockopt(self, *option):
            pass
        def recv(self, count):
            return raw.read(count)
        def send(self, data):
            sent.extend(data)
            return len(data)
        def close(self):
            pass

    def dial(address, timeout, *, source_address):
        host, port = address
        if host == expected:
            host = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0][4][0]
        dials.append((host, port))
        assert host != "127.0.0.1", "Connection attempted to use a rebound address."
        return Wire()

    def wrap(context, sock, *, server_hostname):
        assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
        tls_names.append(server_hostname)
        return sock

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "create_connection", dial)
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", wrap)
    broker = CredentialBroker(env={"TEST_GEMINI_CREDENTIAL": "mock-credential"})
    assert OfficialGeminiClient(_gemini_ref(), broker).generate_content("gemini-demo", {}) == {"candidates": []}
    assert dns_queries == [expected]
    assert dials == [(_PUBLIC, 443)]
    assert tls_names == [expected]
    assert f"\r\nHost: {expected}\r\n".encode().lower() in sent.lower()
