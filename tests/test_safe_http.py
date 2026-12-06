"""
Tests for the SSRF guard (app/verification/safe_http.py). No network is used:
host names are resolved by a fake resolver and the HTTP client is replaced by a scripted fake.
"""
import asyncio
import socket
from unittest.mock import patch

from app.verification import safe_http
from app.verification.safe_http import (
    HostNotFoundError, TooManyRedirectsError, UnsafeURLError, assert_public_url, is_public_address, safe_get,
)


def _resolver_for(mapping):
    """host -> list of IPs. Unknown hosts raise gaierror like a real resolver."""
    def resolve(host, port):
        if host not in mapping:
            raise socket.gaierror("not found")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in mapping[host]]
    return resolve


PUBLIC = _resolver_for({"example.com": ["93.184.216.34"], "evil.test": ["10.0.0.5"],
                        "mixed.test": ["93.184.216.34", "127.0.0.1"], "other.com": ["8.8.8.8"]})


def _run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------ which addresses are allowed

def test_public_addresses_are_allowed_and_internal_ones_are_not():
    assert is_public_address("93.184.216.34") and is_public_address("8.8.8.8")
    assert is_public_address("2606:2800:220:1:248:1893:25c8:1946")
    for bad in ["127.0.0.1", "10.1.2.3", "172.16.0.9", "192.168.1.1", "169.254.169.254", "0.0.0.0",
                "100.64.0.1", "224.0.0.1", "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1", "not-an-ip"]:
        assert not is_public_address(bad), bad


# ------------------------------------------------------------------ URL checks

def test_assert_public_url_accepts_a_public_site():
    _run(assert_public_url("https://example.com/jobs", PUBLIC))


def test_non_http_schemes_are_refused():
    for url in ["file:///etc/passwd", "ftp://example.com/x", "gopher://example.com", "javascript:alert(1)"]:
        try:
            _run(assert_public_url(url, PUBLIC))
            assert False, url
        except UnsafeURLError:
            pass


def test_hosts_that_resolve_to_internal_addresses_are_refused():
    for url in ["http://evil.test/", "http://mixed.test/"]:         # 'mixed' has one public AND one loopback address
        try:
            _run(assert_public_url(url, PUBLIC))
            assert False, url
        except UnsafeURLError:
            pass


def test_ip_literals_are_refused_even_in_tricky_forms():
    real = {"127.0.0.1": ["127.0.0.1"], "169.254.169.254": ["169.254.169.254"], "2130706433": ["127.0.0.1"],
            "[::1]": ["::1"], "::1": ["::1"], "localhost": ["127.0.0.1"]}
    resolver = _resolver_for(real)
    for url in ["http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/", "http://2130706433/",
                "http://[::1]/", "http://localhost:8000/admin"]:
        try:
            _run(assert_public_url(url, resolver))
            assert False, url
        except UnsafeURLError:
            pass


def test_unknown_host_is_not_called_unsafe_just_unreachable():
    try:
        _run(assert_public_url("https://no-such-host.invalid/", PUBLIC))
        assert False
    except HostNotFoundError:
        pass


# ------------------------------------------------------------------ the fetch loop (HTTP client faked)

class FakeResponse:
    def __init__(self, status=200, headers=None, body=b"", encoding="utf-8"):
        self.status_code, self.headers, self.encoding, self._body = status, headers or {}, encoding, body
    async def aiter_bytes(self):
        for i in range(0, len(self._body), 1000):
            yield self._body[i:i + 1000]


def _fake_client(script):
    """script: url -> FakeResponse. Records every URL that was really requested."""
    requested = []

    class FakeClient:
        def __init__(self, **kwargs):
            assert kwargs.get("follow_redirects") is False        # redirects must be handled by safe_get
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        def stream(self, method, url):
            requested.append(url)
            response = script[url]
            class CM:
                async def __aenter__(_):
                    return response
                async def __aexit__(_, *a):
                    return False
            return CM()
    return FakeClient, requested


def test_plain_page_is_fetched():
    Client, requested = _fake_client({"https://example.com/": FakeResponse(200, body="<h1>Jobs ✓</h1>".encode())})
    with patch.object(safe_http.httpx, "AsyncClient", Client):
        result = _run(safe_get("https://example.com/", timeout=5, resolver=PUBLIC))
    assert result.status_code == 200 and "Jobs ✓" in result.text and result.truncated is False
    assert requested == ["https://example.com/"]


def test_redirect_to_a_public_page_is_followed():
    Client, requested = _fake_client({
        "https://example.com/a": FakeResponse(302, {"location": "https://other.com/b"}),
        "https://other.com/b": FakeResponse(200, body=b"hello"),
    })
    with patch.object(safe_http.httpx, "AsyncClient", Client):
        result = _run(safe_get("https://example.com/a", timeout=5, resolver=PUBLIC))
    assert result.text == "hello" and result.final_url == "https://other.com/b"
    assert requested == ["https://example.com/a", "https://other.com/b"]


def test_redirect_to_an_internal_address_is_blocked_before_it_is_requested():
    # the classic SSRF trick: a public page that bounces the server to an internal address
    Client, requested = _fake_client({
        "https://example.com/a": FakeResponse(301, {"location": "http://evil.test/secret"}),
        "http://evil.test/secret": FakeResponse(200, body=b"INTERNAL DATA"),
    })
    with patch.object(safe_http.httpx, "AsyncClient", Client):
        try:
            _run(safe_get("https://example.com/a", timeout=5, resolver=PUBLIC))
            assert False, "must be blocked"
        except UnsafeURLError:
            pass
    assert requested == ["https://example.com/a"]                  # the internal URL was never requested


def test_relative_redirects_work():
    Client, _ = _fake_client({
        "https://example.com/a": FakeResponse(307, {"location": "/b"}),
        "https://example.com/b": FakeResponse(200, body=b"ok"),
    })
    with patch.object(safe_http.httpx, "AsyncClient", Client):
        assert _run(safe_get("https://example.com/a", timeout=5, resolver=PUBLIC)).text == "ok"


def test_redirect_loops_stop():
    Client, requested = _fake_client({"https://example.com/loop": FakeResponse(302, {"location": "https://example.com/loop"})})
    with patch.object(safe_http.httpx, "AsyncClient", Client):
        try:
            _run(safe_get("https://example.com/loop", timeout=5, resolver=PUBLIC, max_redirects=3))
            assert False
        except TooManyRedirectsError:
            pass
    assert len(requested) == 4                                     # first request + 3 redirects, then stop


def test_huge_pages_are_cut_off():
    Client, _ = _fake_client({"https://example.com/big": FakeResponse(200, body=b"x" * 50_000)})
    with patch.object(safe_http.httpx, "AsyncClient", Client):
        result = _run(safe_get("https://example.com/big", timeout=5, resolver=PUBLIC, max_bytes=10_000))
    assert result.truncated is True and len(result.text) == 10_000


def test_a_redirect_without_a_location_header_is_returned_as_is():
    Client, _ = _fake_client({"https://example.com/x": FakeResponse(302, {}, body=b"no location")})
    with patch.object(safe_http.httpx, "AsyncClient", Client):
        result = _run(safe_get("https://example.com/x", timeout=5, resolver=PUBLIC))
    assert result.status_code == 302


def test_unknown_charset_falls_back_to_utf8():
    Client, _ = _fake_client({"https://example.com/c": FakeResponse(200, body=b"abc", encoding="no-such-charset")})
    with patch.object(safe_http.httpx, "AsyncClient", Client):
        assert _run(safe_get("https://example.com/c", timeout=5, resolver=PUBLIC)).text == "abc"
