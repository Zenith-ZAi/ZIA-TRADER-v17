"""B4 exchange connectivity: host pinning, signed validation, real HTTP server."""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from b4_support import (
    MemoryVault,
    create_user,
    login,
    make_auth,
    make_settings,
    sqlite_factory,
)
from core.execution_identity import (
    ExecutionConnectorFactory,
    ExecutionIdentity,
    LiveExecutionUnavailable,
)
from execution.live_gate import LiveGate, LiveGateBlocked
from security.exchange_connection_manager import (
    ExchangeConnectionError,
    ExchangeConnectionManager,
    LiveConnectionRefused,
)
from security.exchange_credential_service import ExchangeCredentialService
from security.exchange_credentials import ExchangeCredentials

KEY = "test-api-key-123456"
SECRET = "test-api-secret-123456"


def _creds() -> ExchangeCredentials:
    return ExchangeCredentials(provider="binance", api_key=KEY, secret_key=SECRET)


def _manager(settings, handler):
    return ExchangeConnectionManager(
        settings, transport=httpx.MockTransport(handler), timeout_seconds=2
    )


def test_signed_request_contains_valid_hmac():
    settings = make_settings()
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["api_key"] = request.headers.get("X-MBX-APIKEY")
        return httpx.Response(
            200, json={"permissions": ["SPOT"], "accountType": "SPOT"}
        )

    result = _manager(settings, handler).validate(
        exchange="binance", environment="testnet", credentials=_creds()
    )
    assert result.passed is True
    assert result.status == "passed"
    assert result.account_identity == "SPOT"
    assert result.permissions == ("SPOT",)
    assert captured["api_key"] == KEY
    parsed = urlparse(captured["url"])
    assert parsed.hostname == "testnet.binance.vision"
    assert parsed.path == "/api/v3/account"
    query = parse_qs(parsed.query)
    signature = query.pop("signature")[0]
    rebuilt = "&".join(f"{key}={query[key][0]}" for key in query)
    expected = hmac.new(SECRET.encode(), rebuilt.encode(), hashlib.sha256).hexdigest()
    assert signature == expected
    assert SECRET not in captured["url"]


def test_missing_permissions_marks_unverified():
    settings = make_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"accountType": "SPOT"})

    result = _manager(settings, handler).validate(
        exchange="binance", environment="testnet", credentials=_creds()
    )
    assert result.passed is True
    assert result.status == "permissions_unverified"


@pytest.mark.parametrize(
    ("status_code", "payload", "expected"),
    [
        (401, {"code": -2015, "msg": "Invalid API-key"}, "invalid_key_or_permissions"),
        (400, {"code": -1022, "msg": "bad signature"}, "signature_invalid"),
        (451, {"code": 0, "msg": "restricted"}, "restricted_location"),
        (500, {"code": -1000, "msg": "oops"}, "exchange_error"),
    ],
)
def test_error_mapping_never_leaks_body(status_code, payload, expected):
    settings = make_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json=payload)

    result = _manager(settings, handler).validate(
        exchange="binance", environment="testnet", credentials=_creds()
    )
    assert result.passed is False
    assert result.error_code == expected
    assert "Invalid API-key" not in repr(result)


def test_redirects_are_refused():
    settings = make_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example/steal"})

    result = _manager(settings, handler).validate(
        exchange="binance", environment="testnet", credentials=_creds()
    )
    assert result.passed is False
    assert result.error_code == "unexpected_redirect"


def test_timeout_and_transport_error_are_fail_closed():
    settings = make_settings()

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("boom", request=request)

    result = _manager(settings, timeout_handler).validate(
        exchange="binance", environment="testnet", credentials=_creds()
    )
    assert result.passed is False and result.error_code == "timeout"

    def broken_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    result = _manager(settings, broken_handler).validate(
        exchange="binance", environment="testnet", credentials=_creds()
    )
    assert result.passed is False and result.error_code == "transport_error"


def test_host_pinning_rejects_wrong_host_and_plain_http():
    settings = make_settings(BINANCE_BASE_URL_TESTNET="https://demo-api.binance.com/api")
    manager = ExchangeConnectionManager(settings, transport=httpx.MockTransport(lambda r: None))
    with pytest.raises(ExchangeConnectionError):
        manager.validate(exchange="binance", environment="testnet", credentials=_creds())

    settings = make_settings(BINANCE_BASE_URL_TESTNET="http://testnet.binance.vision/api")
    manager = ExchangeConnectionManager(settings, transport=httpx.MockTransport(lambda r: None))
    with pytest.raises(ExchangeConnectionError):
        manager.validate(exchange="binance", environment="testnet", credentials=_creds())


def test_live_refused_before_network_when_gate_closed():
    settings = make_settings()
    called = []

    def handler(request: httpx.Request) -> httpx.Response:
        called.append(request)
        return httpx.Response(200, json={})

    manager = _manager(settings, handler)
    with pytest.raises(LiveConnectionRefused):
        manager.validate(exchange="binance", environment="live", credentials=_creds())
    assert called == []


def test_real_local_http_server_validation():
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            signature = query.pop("signature")[0]
            rebuilt = "&".join(f"{key}={query[key][0]}" for key in query)
            expected = hmac.new(SECRET.encode(), rebuilt.encode(), hashlib.sha256).hexdigest()
            seen["api_key"] = self.headers.get("X-MBX-APIKEY")
            seen["signature_ok"] = hmac.compare_digest(signature, expected)
            body = json.dumps({"permissions": ["SPOT"], "accountType": "SPOT"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        settings = make_settings(
            BINANCE_BASE_URL_TESTNET=f"http://127.0.0.1:{port}/api",
        )
        manager = ExchangeConnectionManager(
            settings, timeout_seconds=3, allow_localhost=True
        )
        result = manager.validate(
            exchange="binance", environment="testnet", credentials=_creds()
        )
        assert result.passed is True
        assert seen["api_key"] == KEY
        assert seen["signature_ok"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def env():
    settings = make_settings()
    factory = sqlite_factory()
    auth = make_auth(settings, factory)
    create_user(auth, "alice")
    principal, _tokens = login(auth, "alice")
    vault = MemoryVault()
    service = ExchangeCredentialService(settings, factory, vault)
    gate = LiveGate(settings, factory)
    return settings, factory, service, gate, principal


def test_connector_factory_builds_testnet_adapter_from_vault(env):
    settings, _factory, service, gate, principal = env
    view = service.create(
        principal,
        exchange="binance",
        environment="testnet",
        account_label="main",
        api_key=KEY,
        api_secret=SECRET,
    )
    service.mark_validated(
        principal.user_id, view.credential_id, passed=True, permissions=("SPOT",)
    )
    identity = ExecutionIdentity.from_user(
        principal, credential_id=view.credential_id, environment="testnet"
    )
    connector = ExecutionConnectorFactory(settings, service, gate).build(identity)
    adapter = connector._adapter
    assert adapter.base_url == "https://testnet.binance.vision/api"
    assert adapter.api_key == KEY
    assert adapter.secret_key == SECRET
    # The global settings object is never mutated by the per-identity copy.
    assert settings.BINANCE_BASE_URL_TESTNET == "https://testnet.binance.vision/api"
    assert settings.BINANCE_MODE != "testnet"


def test_connector_factory_rejects_environment_mismatch(env):
    settings, _factory, service, gate, principal = env
    view = service.create(
        principal,
        exchange="binance",
        environment="testnet",
        account_label="main",
        api_key=KEY,
        api_secret=SECRET,
    )
    service.mark_validated(principal.user_id, view.credential_id, passed=True)
    identity = ExecutionIdentity.from_user(
        principal, credential_id=view.credential_id, environment="demo"
    )
    with pytest.raises(Exception):
        ExecutionConnectorFactory(settings, service, gate).build(identity)


def test_connector_factory_live_is_blocked(env):
    settings, _factory, service, gate, principal = env
    identity = ExecutionIdentity.from_user(
        principal, credential_id="00000000-0000-4000-8000-000000000000", environment="live"
    )
    with pytest.raises(LiveGateBlocked):
        ExecutionConnectorFactory(settings, service, gate).build(identity)


def test_live_credential_creation_requires_admin(env):
    settings, factory, service, gate, principal = env
    open_settings = make_settings(
        LIVE_KILL_SWITCH=False,
        LIVE_TRADING_ENABLED=True,
        LIVE_MODE=True,
        EXCHANGE_LIVE_CONNECTION_ENABLED=True,
        LIVE_RISK_CONFIG_APPROVED=True,
    )
    open_service = ExchangeCredentialService(open_settings, factory, MemoryVault())
    from security.exchange_credential_service import CredentialForbidden

    with pytest.raises(CredentialForbidden):
        open_service.create(
            principal,
            exchange="binance",
            environment="live",
            account_label="live",
            api_key=KEY,
            api_secret=SECRET,
        )
