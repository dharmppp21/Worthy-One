"""Rate limiting behind the VM's reverse proxies (Caddy -> nginx -> backend).

Uses uvicorn's real ProxyHeadersMiddleware with the exact FORWARDED_ALLOW_IPS
value from deploy/docker-compose.vm.yml, so changing that value breaks these
tests instead of silently putting every client back into one bucket.
"""

import asyncio
import re
import time
from pathlib import Path

from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.middleware import rate_limit
from app.middleware.rate_limit import _SlidingWindow

VM_COMPOSE = Path(__file__).resolve().parents[2] / "deploy" / "docker-compose.vm.yml"


def _vm_trusted_proxies() -> str:
    match = re.search(r"FORWARDED_ALLOW_IPS=(\S+)", VM_COMPOSE.read_text(encoding="utf-8"))
    assert match, "deploy/docker-compose.vm.yml must set FORWARDED_ALLOW_IPS"
    return match.group(1)


def _client_ip_seen_by_backend(peer: str, x_forwarded_for: str) -> str:
    """Run one request through uvicorn's proxy middleware; return request.client.host."""
    seen = {}

    async def app(scope, receive, send):
        seen["client"] = scope["client"][0]

    scope = {
        "type": "http",
        "client": (peer, 40000),
        "headers": [(b"x-forwarded-for", x_forwarded_for.encode())],
    }
    middleware = ProxyHeadersMiddleware(app, trusted_hosts=_vm_trusted_proxies())
    asyncio.run(middleware(scope, None, None))
    return seen["client"]


def test_real_client_ip_survives_caddy_and_nginx():
    # Caddy sets X-Forwarded-For to the client; nginx appends Caddy's address
    # and connects from its own container address.
    assert _client_ip_seen_by_backend("172.18.0.3", "203.0.113.5, 172.18.0.4") == "203.0.113.5"


def test_untrusted_peer_cannot_spoof_its_address():
    assert _client_ip_seen_by_backend("198.51.100.7", "1.2.3.4") == "198.51.100.7"


def test_each_client_gets_its_own_bucket():
    window = _SlidingWindow(max_requests=1, window_seconds=60)
    a = _client_ip_seen_by_backend("172.18.0.3", "203.0.113.5, 172.18.0.4")
    b = _client_ip_seen_by_backend("172.18.0.3", "198.51.100.9, 172.18.0.4")
    assert window.is_allowed(a)
    assert not window.is_allowed(a)
    assert window.is_allowed(b)


def test_429_tells_the_client_when_to_retry(client, reset_store, monkeypatch):
    monkeypatch.setattr(rate_limit._rate_limiter, "_max_requests", 0)
    resp = client.post("/v1/traces", content=b"", headers={"Content-Type": "application/x-protobuf"})
    assert resp.status_code == 429
    assert 1 <= int(resp.headers["Retry-After"]) <= 60


def test_idle_clients_are_forgotten():
    window = _SlidingWindow(max_requests=5, window_seconds=60)
    window.is_allowed("203.0.113.5")
    window._requests["203.0.113.5"] = [time.monotonic() - 120]  # last seen 2 min ago
    window._last_sweep = time.monotonic() - 61
    window.is_allowed("198.51.100.9")
    assert "203.0.113.5" not in window._requests


def test_forged_header_passed_through_by_caddy_is_ignored():
    # Worst case: Caddy keeps a client-supplied X-Forwarded-For and appends the
    # real client. Reading right to left, the first untrusted (public) address
    # is still the real client, so the forged 1.2.3.4 is never used.
    seen = _client_ip_seen_by_backend("172.18.0.3", "1.2.3.4, 203.0.113.5, 172.18.0.4")
    assert seen == "203.0.113.5"
