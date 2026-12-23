"""B4-WS — user-data stream via WebSocket API: unitários e integração real.

Os testes reais usam as credenciais da Testnet herdadas (`BINANCE_TESTNET_KEY/
SECRET`) e ficam SKIPPED sem elas; skip não aprova a integração.
"""
from __future__ import annotations

import asyncio
import json
import os

import pytest

from b4_support import make_settings
from execution.user_data_stream import (
    UserDataStream,
    UserDataStreamConfigError,
    UserDataStreamError,
    signed_subscription_params,
    ws_api_url,
)
from security.exchange_credentials import ExchangeCredentials

TESTNET_KEY = (os.getenv("BINANCE_TESTNET_KEY") or os.getenv("BINANCE_API_KEY") or "").strip()
TESTNET_SECRET = (
    os.getenv("BINANCE_TESTNET_SECRET") or os.getenv("BINANCE_SECRET_KEY") or ""
).strip()
requires_testnet = pytest.mark.skipif(
    not TESTNET_KEY or not TESTNET_SECRET,
    reason="B4-WS: exige BINANCE_TESTNET_KEY/SECRET (nenhuma chamada sem isso)",
)

# HMAC-SHA256 de "apiKey=key-123456&recvWindow=5000&timestamp=1700000000000"
EXPECTED_SIGNATURE = "b5f17bc5e4ca4a69fd5f4612e94f832b7d751faad533ba7256ac4f1daf588f29"


def _creds() -> ExchangeCredentials:
    return ExchangeCredentials(provider="binance", api_key="key-123456", secret_key="secret-123456")


class FakeWS:
    """Scripted WS API peer: responds to subscribe, then yields events."""

    def __init__(self, events: list[str], *, status: int = 200, error: dict | None = None) -> None:
        self.events = list(events)
        self.status = status
        self.error = error
        self.sent: list[dict] = []
        self.closed = False
        self._pending_response: str | None = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True
        return False

    async def send(self, raw: str) -> None:
        request = json.loads(raw)
        self.sent.append(request)
        response: dict = {"id": request["id"], "status": self.status}
        if self.status == 200:
            response["result"] = {"subscriptionId": f"sub-{len(self.sent)}"}
        else:
            response["error"] = self.error or {"code": -2015, "msg": "Invalid API-key, IP, or permissions for action."}
        self._pending_response = json.dumps(response)

    async def recv(self) -> str:
        if self._pending_response is None:
            raise AssertionError("recv antes do subscribe")
        pending, self._pending_response = self._pending_response, None
        return pending

    def __aiter__(self):
        async def generator():
            for event in self.events:
                yield event

        return generator()

    async def close(self) -> None:
        self.closed = True


def _connect_script(script: list[FakeWS]):
    def connect(_url, **_kwargs):
        return script.pop(0)

    return connect


def test_signed_params_match_known_hmac_vector():
    params = signed_subscription_params(
        "key-123456", "secret-123456", recv_window=5000, timestamp_ms=1700000000000
    )
    assert params == {
        "apiKey": "key-123456",
        "recvWindow": 5000,
        "timestamp": 1700000000000,
        "signature": EXPECTED_SIGNATURE,
    }
    with pytest.raises(UserDataStreamConfigError):
        signed_subscription_params("", "secret")


def test_ws_api_url_pins_host_and_override_only_in_development():
    assert ws_api_url("testnet") == "wss://ws-api.testnet.binance.vision/ws-api/v3"
    assert ws_api_url("live") == "wss://ws-api.binance.com/ws-api/v3"
    with pytest.raises(UserDataStreamConfigError):
        ws_api_url("paper")
    dev = make_settings(USER_DATA_STREAM_URL_OVERRIDE="ws://127.0.0.1:8765/ws-api/v3")
    assert ws_api_url("testnet", settings=dev) == "ws://127.0.0.1:8765/ws-api/v3"
    prod = make_settings(
        ENVIRONMENT="production", USER_DATA_STREAM_URL_OVERRIDE="ws://127.0.0.1:8765"
    )
    assert ws_api_url("testnet", settings=prod).startswith("wss://ws-api.testnet.binance.vision")


def test_run_once_subscribes_dispatches_and_dedupes():
    events: list[dict] = []
    report = {"e": "executionReport", "E": 1000, "s": "BTCUSDT", "c": "abc", "i": 7, "X": "FILLED"}
    fake = FakeWS([json.dumps(report), json.dumps(report), json.dumps({"e": "balanceUpdate", "E": 1001, "a": "USDT"})])
    stream = UserDataStream(
        make_settings(), "testnet", _creds(), on_event=events.append, connect=_connect_script([fake])
    )

    asyncio.run(stream.run_once())
    assert stream.stats.subscriptions == 1
    assert len(events) == 2
    assert stream.stats.duplicates == 1
    assert stream.stats.messages_by_type["executionReport"] == 2
    sent = fake.sent[0]
    assert sent["method"] == "userDataStream.subscribe.signature"
    assert sent["params"]["signature"]
    assert "secret-123456" not in json.dumps(sent)
    assert "secret-123456" not in repr(stream)


def test_rejected_subscription_raises_sanitized_error():
    fake = FakeWS([], status=401, error={"code": -2015, "msg": "Invalid API-key key-123456."})
    stream = UserDataStream(make_settings(), "testnet", _creds(), connect=_connect_script([fake]))
    with pytest.raises(UserDataStreamError) as excinfo:
        asyncio.run(stream.run_once())
    assert "-2015" in str(excinfo.value)
    assert "key-123456" not in str(excinfo.value)
    assert "secret-123456" not in str(excinfo.value)


def test_terminated_session_resubscribes_on_next_cycle():
    first = FakeWS([json.dumps({"e": "eventStreamTerminated", "E": 1000})])
    second = FakeWS([])
    stream = UserDataStream(
        make_settings(),
        "testnet",
        _creds(),
        connect=_connect_script([first, second]),
        max_reconnect_attempts=1,
        backoff_base_seconds=0.05,
    )

    async def scenario():
        async def no_sleep(_seconds):
            return None

        stream._sleep = no_sleep
        return await stream.run_forever()

    state = asyncio.run(scenario())
    assert stream.stats.subscriptions == 2
    assert stream.stats.stream_terminated == 1
    assert stream.stats.reconnects == 1
    assert state.value == "failed"  # segunda sessão sem eventos esgotou as tentativas


@requires_testnet
def test_real_testnet_subscription_is_accepted():
    stream = UserDataStream(
        make_settings(),
        "testnet",
        ExchangeCredentials(provider="binance", api_key=TESTNET_KEY, secret_key=TESTNET_SECRET),
        max_reconnect_attempts=0,
    )

    async def scenario():
        task = asyncio.create_task(stream.run_forever())
        for _ in range(100):
            if stream.stats.subscriptions == 1:
                break
            await asyncio.sleep(0.1)
        assert stream.stats.subscriptions == 1, stream.stats.as_dict()
        await stream.stop()
        return await asyncio.wait_for(task, timeout=10)

    state = asyncio.run(scenario())
    assert state.value in {"stopped", "failed"}
    assert stream.stats.last_error in {None, "ConnectionClosedError", "ConnectionClosedOK"}
