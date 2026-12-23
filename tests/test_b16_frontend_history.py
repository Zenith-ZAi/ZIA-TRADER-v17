"""B16 persisted history/API/frontend contracts; no orders or production claims."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import delete, func, select

from core.historical_catalog import CERTIFIED_HISTORY_DATASETS, ingest_certified_history, load_certified_history
from core.persisted_candles import candle_catalog, candle_page, normalize_symbol, parse_cursor, strict_gap_count
from database import MarketCandle, MarketCandleDataset
from database_manager import DatabaseManager
from scripts.sandbox.b16_populate_history import assert_local_development_target
from tests.test_b14_integration import make_harness

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.now(timezone.utc).replace(microsecond=0)
BINANCE = CERTIFIED_HISTORY_DATASETS[0]
YAHOO = CERTIFIED_HISTORY_DATASETS[1]


@pytest.fixture(scope="module")
def history_db(tmp_path_factory):
    db = DatabaseManager(f"sqlite:///{tmp_path_factory.mktemp('b16') / 'history.sqlite'}")
    db.create_tables()
    first = ingest_certified_history(db)
    second = ingest_certified_history(db)
    return db, first, second


def _page(db, **kwargs):
    values = dict(symbol="BTC/USDT", timeframe="1h", source="binance_public", limit=50)
    values.update(kwargs)
    return candle_page(db, **values)


def _rows_for_api(db, source="binance_public"):
    dataset = BINANCE if source == "binance_public" else YAHOO
    frame, _ = load_certified_history(dataset)
    return [{"source": source, "asset_class": "crypto", "symbol": "BTC/USDT", "timeframe": "1h",
             "timestamp": stamp.to_pydatetime(), "open": row.open, "high": row.high, "low": row.low,
             "close": row.close, "volume": row.volume} for stamp, row in frame.iterrows()]


def test_certified_registry_preserves_provider_quote_and_sha(history_db):
    _, report, _ = history_db
    assert [item["rows_validated"] for item in report["datasets"]] == [120, 720]
    assert YAHOO.source == "yahoo_finance_api"
    assert YAHOO.price_unit == "USD" and YAHOO.provider_symbol == "BTC-USD"
    assert "not_BTCUSDT" in YAHOO.quote_status
    assert all(len(item["sha256"]) == 64 for item in report["datasets"])
    assert all(item["orders_sent"] == 0 for item in report["datasets"])


def test_ingestion_is_idempotent_and_persists_metadata(history_db):
    db, _, second = history_db
    assert all(item["rows_upserted"] == count for item, count in zip(second["datasets"], [120, 720]))
    with db.SessionLocal() as session:
        assert session.execute(select(func.count()).select_from(MarketCandle)).scalar_one() == 840
        assert session.execute(select(func.count()).select_from(MarketCandleDataset)).scalar_one() == 2
        assert session.execute(select(func.count()).select_from(MarketCandle).where(MarketCandle.source == "alpha_vantage")).scalar_one() == 0


def test_tampered_dataset_fails_before_db_write(tmp_path):
    source = ROOT / YAHOO.manifest_path
    target = tmp_path / source.name
    shutil.copyfile(source, target)
    with target.open("ab") as handle:
        handle.write(b"tampered\n")
    db = DatabaseManager(f"sqlite:///{tmp_path / 'tampered.sqlite'}")
    db.create_tables()
    dataset = dataset = replace(YAHOO, manifest_path=str(target))
    with pytest.raises(ValueError, match="dataset_hash_mismatch"):
        load_certified_history(dataset, root=tmp_path)
    with pytest.raises(ValueError, match="dataset_hash_mismatch"):
        ingest_certified_history(db, datasets=(dataset,), root=tmp_path)
    with db.SessionLocal() as session:
        assert session.execute(select(func.count()).select_from(MarketCandle)).scalar_one() == 0


def test_provenance_hash_change_is_rejected_and_metadata_not_overwritten(history_db):
    db, _, _ = history_db
    with db.SessionLocal() as session:
        original = session.get(MarketCandleDataset, ("BTC/USDT", "1h", "binance_public", "crypto"))
        record = {column.name: getattr(original, column.name) for column in MarketCandleDataset.__table__.columns}
    record["dataset_sha256"] = "a" * 64
    with pytest.raises(ValueError, match="dataset_provenance_hash_conflict"):
        db.register_market_candle_dataset(record)
    with db.SessionLocal() as session:
        assert session.get(MarketCandleDataset, ("BTC/USDT", "1h", "binance_public", "crypto")).dataset_sha256 == BINANCE.sha256


def test_pagination_newest_first_cursor_no_overlap_or_duplicates(history_db):
    db, _, _ = history_db
    first = _page(db, limit=60)
    second = _page(db, limit=60, cursor=first["next_cursor"])
    stamps = [item["timestamp"] for page in [first, second] for item in page["items"]]
    assert len(stamps) == 120 and len(set(stamps)) == 120
    assert max(pd.Timestamp(s["timestamp"]) for s in second["items"]) < min(pd.Timestamp(s["timestamp"]) for s in first["items"])
    assert [pd.Timestamp(s["timestamp"]) for s in first["items"]] == sorted(pd.Timestamp(s["timestamp"]) for s in first["items"])
    assert first["items"][-1]["timestamp"] > second["items"][0]["timestamp"]
    assert first["has_more_older"] is True and second["has_more_older"] is False
    assert second["next_cursor"] is None
    assert first["closed_rows_total"] == 120
    assert all(item["closed_at"] > item["timestamp"] for item in first["items"])
    full = _page(db, limit=200)
    assert full["page_rows"] == 120 and full["has_more_older"] is False


def test_open_candle_excluded_by_its_close_not_just_timestamp(history_db):
    db, _, _ = history_db
    frame, _ = load_certified_history(BINANCE)
    as_of = frame.index[-1].to_pydatetime().replace(minute=10)
    page = _page(db, as_of=as_of, limit=200)
    assert len(page["items"]) == 119
    assert pd.Timestamp(page["items"][-1]["closed_at"]) == frame.index[-1]
    assert pd.Timestamp(page["items"][-1]["timestamp"]) < as_of


def test_cursor_timezone_future_and_malformed_are_rejected(history_db):
    db, _, _ = history_db
    cutoff = NOW - timedelta(hours=1)
    assert parse_cursor("2026-01-01T00:00:00+00:00", cutoff) == datetime(2026, 1, 1)
    assert parse_cursor("2026-01-01T00:00:00Z", cutoff) == datetime(2026, 1, 1)
    for cursor in ["future", "<script>", "x" * 65]:
        with pytest.raises(ValueError, match="invalid_candle_cursor"):
            parse_cursor(cursor, cutoff)
    with pytest.raises(ValueError, match="candle_cursor_in_future"):
        parse_cursor((NOW + timedelta(hours=3)).isoformat(), cutoff)


@pytest.mark.parametrize("kwargs,error", [
    ({"limit": 0}, "candle_limit_must_be_1_to_500"), ({"limit": 501}, "candle_limit_must_be_1_to_500"),
    ({"limit": True}, "candle_limit_must_be_1_to_500"), ({"source": "mainnet"}, "candle_source_not_authorized"),
    ({"source": "yahoo_chart"}, "candle_source_not_authorized"),
    ({"symbol": "<img src=x>"}, "invalid_symbol"), ({"symbol": ""}, "invalid_symbol"),
    ({"timeframe": "2h"}, "unsupported_timeframe"),
])
def test_history_bounds_and_identity_are_validated(history_db, kwargs, error):
    db, _, _ = history_db
    with pytest.raises(ValueError, match=error):
        _page(db, **kwargs)


def test_symbol_is_case_and_whitespace_normalized(history_db):
    db, _, _ = history_db
    assert normalize_symbol("  btc/usdt ") == "BTC/USDT"
    assert _page(db, symbol=" btc/usdt ", limit=1)["page_rows"] == 1


def test_strict_gaps_hold_and_continuous_page_does_not_claim_gaps(history_db):
    db, _, _ = history_db
    assert strict_gap_count(pd.DataFrame(), "1h") == 0
    binance = _page(db, limit=200)
    yahoo = _page(db, source="yahoo_finance_api", limit=200)
    assert binance["missing_intervals_within_page"] == 0
    assert yahoo["missing_intervals_within_page"] >= 1


def test_catalog_reports_raw_closed_rows_lower_bound_gaps_and_provenance(history_db):
    db, _, _ = history_db
    catalog = candle_catalog(db)
    assert catalog["schema_version"] == "b16_candle_catalog_v1"
    assert catalog["total_datasets"] == 2 and catalog["orders_sent"] == 0
    assert catalog["execution_authorized"] is False
    by_source = {item["source"]: item for item in catalog["datasets"]}
    assert by_source["binance_public"]["observed_rows"] == 120
    assert by_source["binance_public"]["closed_rows_total"] == 120
    assert by_source["binance_public"]["missing_intervals_estimate"] == 0
    assert by_source["yahoo_finance_api"]["observed_rows"] == 720
    assert by_source["yahoo_finance_api"]["missing_intervals_estimate"] >= 1
    assert by_source["yahoo_finance_api"]["dataset_provenance"]["price_unit"] == "USD"
    assert by_source["yahoo_finance_api"]["provenance_status"] == "dataset_manifest_verified_at_ingestion"
    assert by_source["yahoo_finance_api"]["dataset_provenance"]["verification"] == "sha256_verified_at_ingestion_not_revalidated_on_read"


def test_catalog_filters_bounds_and_bounded_aggregates(history_db):
    db, _, _ = history_db
    filtered = candle_catalog(db, source="yahoo_finance_api")
    assert filtered["total_datasets"] == 1
    limited = candle_catalog(db, limit=1)
    assert limited["has_more"] is True and len(limited["datasets"]) == 1
    assert candle_catalog(db, symbol="NO/SUCH", timeframe="1h")["datasets"] == []
    for limit in [0, 101, True]:
        with pytest.raises(ValueError, match="catalog_limit_must_be_1_to_100"):
            candle_catalog(db, limit=limit)
    with pytest.raises(ValueError, match="candle_source_not_authorized"):
        candle_catalog(db, source="unknown")


def test_api_requires_auth_and_empty_database_is_not_filled_with_fake_prices(tmp_path):
    harness = make_harness(tmp_path)
    try:
        for route in ["/market/candles?symbol=BTC/USDT", "/market/candles/catalog", "/market/candles/analysis?symbol=BTC/USDT"]:
            assert harness.client.get(route).status_code == 401
        catalog = harness.client.get("/market/candles/catalog", headers=harness.headers)
        assert catalog.status_code == 200 and catalog.json()["datasets"] == []
        empty = harness.client.get("/market/candles?symbol=BTC/USDT", headers=harness.headers)
        assert empty.status_code == 200
        assert empty.json()["items"] == [] and empty.json()["closed_rows_total"] == 0
        assert empty.json()["next_cursor"] is None and empty.json()["orders_sent"] == 0
    finally:
        harness.client.close()


def test_api_persisted_history_and_catalog_contract(tmp_path):
    harness = make_harness(tmp_path)
    try:
        ingest_certified_history(harness.db)
        response = harness.client.get("/market/candles?symbol=BTC/USDT&source=binance_public&limit=50", headers=harness.headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["schema_version"] == "b16_persisted_candles_v1"
        assert body["authoritative_backend"] is True and body["execution_authorized"] is False
        assert body["page_rows"] == 50 and body["has_more_older"] is True
        assert body["dataset_provenance"]["dataset_sha256"] == BINANCE.sha256
        older = harness.client.get("/market/candles", params={"symbol": "BTC/USDT", "limit": 50, "cursor": body["next_cursor"]}, headers=harness.headers)
        assert older.status_code == 200 and older.json()["page_rows"] == 50
        catalog = harness.client.get("/market/candles/catalog?source=yahoo_finance_api", headers=harness.headers)
        assert catalog.status_code == 200
        assert catalog.json()["total_datasets"] == 1
        assert catalog.json()["datasets"][0]["dataset_provenance"]["provider_symbol"] == "BTC-USD"
        import asyncio
        assert not asyncio.run(harness.broker.get_open_orders())
        assert not asyncio.run(harness.broker.get_positions())
    finally:
        harness.client.close()


def test_api_invalid_parameters_are_400_and_db_error_sanitized(tmp_path):
    harness = make_harness(tmp_path)
    try:
        for route in ["/market/candles?symbol=BTC/USDT&limit=0", "/market/candles?symbol=%3Cscript%3E",
                      "/market/candles?symbol=BTC/USDT&source=mainnet", "/market/candles/catalog?limit=101",
                      "/market/candles/catalog?symbol=%3Cscript%3E"]:
            assert harness.client.get(route, headers=harness.headers).status_code == 400
        harness.db.SessionLocal = lambda: (_ for _ in ()).throw(RuntimeError("postgres password=never-print"))
        for route in ["/market/candles?symbol=BTC/USDT", "/market/candles/catalog", "/market/candles/analysis?symbol=BTC/USDT"]:
            response = harness.client.get(route, headers=harness.headers)
            assert response.status_code == 503 and "never-print" not in response.text
    finally:
        harness.client.close()


def test_api_yahoo_source_gaps_return_hold_and_legacy_alias_remains_read_only(tmp_path):
    harness = make_harness(tmp_path)
    try:
        ingest_certified_history(harness.db)
        response = harness.client.get("/market/candles/analysis?symbol=BTC/USDT&source=yahoo_finance_api&limit=120", headers=harness.headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "insufficient_coverage"
        assert body["action"] == "hold" and body["score"] == 0.0
        assert body["indicators"] == {} and body["patterns"] == []
        assert body["dataset_provenance"]["price_unit"] == "USD"
        assert body["execution_authorized"] is False and body["orders_sent"] == 0
        legacy = harness.client.get("/market/candles/analysis?symbol=BTC/USDT&source=alpha_vantage", headers=harness.headers)
        assert legacy.status_code == 200
        assert legacy.json()["dataset_provenance"] is None
        assert legacy.json()["execution_authorized"] is False
    finally:
        harness.client.close()


@pytest.mark.parametrize("url", ["postgresql+psycopg2://u:p@remote:5432/db", "sqlite:///tmp/unapproved.db", "mysql://u:p@localhost/db"])
def test_ingestion_script_refuses_remote_and_unapproved_targets(monkeypatch, url):
    monkeypatch.setenv("ENVIRONMENT", "development")
    with pytest.raises(SystemExit):
        assert_local_development_target(url)
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(SystemExit):
        assert_local_development_target("sqlite:///./data/zia_trader.db")


def test_real_postgresql_pagination_provenance_and_isolation(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url or not url.startswith("postgresql"):
        pytest.skip("TEST_DATABASE_URL local PostgreSQL não configurada; rodar explicitamente com o serviço local")
    db = DatabaseManager(url)
    db.create_tables()
    source = "binance_public"
    symbol = f"B16TEST/{uuid.uuid4().hex[:12]}"
    # Internal edge-fixture DB only: no externally certified provenance is claimed.
    frame, _ = load_certified_history(BINANCE)
    rows = _rows_for_api(db)
    for row in rows:
        row["source"] = source; row["symbol"] = symbol
    try:
        assert db.upsert_market_candles(rows) == 120
        assert db.upsert_market_candles(rows) == 120
        first = candle_page(db, symbol=symbol, timeframe="1h", source=source, limit=50)
        second = candle_page(db, symbol=symbol, timeframe="1h", source=source, limit=50, cursor=first["next_cursor"])
        assert first["page_rows"] == second["page_rows"] == 50
        assert first["items"][-1]["timestamp"] > second["items"][0]["timestamp"]
        assert first["dataset_provenance"] is None
        assert candle_catalog(db, source=source)["datasets"][0]["provenance_status"] == "unregistered_provider_claim"
    finally:
        with db.SessionLocal() as session:
            session.execute(delete(MarketCandle).where(MarketCandle.symbol == symbol))
            session.execute(delete(MarketCandleDataset).where(MarketCandleDataset.symbol == symbol))
            session.commit()
        db.engine.dispose()


def test_javascript_history_contract_chart_and_invalid_guards(history_db, tmp_path):
    db, _, _ = history_db
    page = _page(db, limit=60)
    catalog = candle_catalog(db)
    script = '''const fs=require("fs"),vm=require("vm");
const c={};vm.runInNewContext(fs.readFileSync("web/state.js","utf8"),c);const s=c.ZIAState;
const h=JSON.parse(fs.readFileSync(process.argv[2],"utf8"));const k=JSON.parse(fs.readFileSync(process.argv[3],"utf8"));
const out={rows:s.validateHistory(h).bars.length,catalog:s.validateCatalog(k).datasets.length};
const g=s.candleChart(h,{width:900,height:300});
if(g.points.length!==60||g.points.some(p=>Object.values(p).filter(v=>typeof v==="number").some(v=>!Number.isFinite(v))))throw Error("geometry");
if(s.candleChart(h).points[0].x>=g.points[g.points.length-1].x)throw Error("order");
if(!g.timeTicks.every(t=>t.label.endsWith("UTC")))throw Error("timezone");
const mutations=[x=>x.items.reverse(),x=>{x.items[0].close=-1},x=>{x.items[0].closed_at=x.items[0].timestamp},
 x=>{x.items[1].timestamp=x.items[0].timestamp},x=>{x.items[0].timestamp="2026-01-01T00:00:00"},
 x=>{x.execution_authorized=true},x=>{x.production_eligible=true},x=>{x.source="mainnet"}];
for(const mutate of mutations){const bad=JSON.parse(JSON.stringify(h));mutate(bad);let failed=false;
 try{s.validateHistory(bad)}catch{failed=true}if(!failed)throw Error("invalid history accepted")}
const badK=JSON.parse(JSON.stringify(k));badK.authoritative_backend=false;
let failedCatalog=false;try{s.validateCatalog(badK)}catch{failedCatalog=true}if(!failedCatalog)throw Error("invalid catalog accepted");
const d=s.validateCatalog(k).datasets[0];if(s.datasetKey(d)!==JSON.stringify([d.symbol,d.timeframe,d.source])||s.datasetKey(d)!==s.datasetKey({...d}))throw Error("dataset selection key");
if(s.analysisEnabled(20)||!s.analysisEnabled(35)||!s.analysisEnabled(100)||s.analysisEnabled(100,true)||s.analysisEnabled(501)||s.analysisEnabled(Infinity)||s.analysisEnabled("35"))throw Error("visible analysis bounds");
const a=s.analysisPresentation({schema_version:"b15_candle_analysis_v1",action:"hold",status:"stale_data",score:0,confidence:0.5,execution_authorized:false,production_eligible:false,orders_sent:0,rows_used:60,indicators:{},patterns:[],reasons:["histórico"]});
if(a.indicators.length||a.action!=="HOLD")throw Error("analysis authority");console.log(JSON.stringify(out));
'''
    script_path, page_path, catalog_path = tmp_path / "history_check.js", tmp_path / "history.json", tmp_path / "catalog.json"
    script_path.write_text(script); page_path.write_text(json.dumps(page)); catalog_path.write_text(json.dumps(catalog))
    result = subprocess.run(["node", str(script_path), str(page_path), str(catalog_path)], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"rows": 60, "catalog": 2}


def test_frontend_has_no_cdn_inline_html_token_storage_or_analyze_wrong_endpoint():
    for name in ["index.html", "app.js", "state.js", "styles.css"]:
        assert (ROOT / "web" / name).read_text()
    app = (ROOT / "web" / "app.js").read_text()
    html = (ROOT / "web" / "index.html").read_text()
    assert "innerHTML" not in app and "localStorage" not in app and "sessionStorage" not in app
    assert "sequence !== state.historySeq" in app and "key !== selectedDataset()" in app
    assert "analysisEnabled(state.historyVisibleRows, state.historyBusy)" in app
    assert "limit: String(state.historyVisibleRows)" in app
    assert app.count("clearHistoryData();") == 2
    assert "clearHistoryData(); clearAnalysis" not in app
    assert "token !== state.token" in app and "analysisPresentation(raw)" in app
    assert "https://" not in html
    for element in ["history-dataset", "history-chart", "history-error", "history-older-button", "analysis-status", "analysis-indicators"]:
        assert f'id="{element}"' in html


def test_hidden_login_and_dashboard_cannot_be_overridden_by_layout_styles():
    css = (ROOT / "web" / "styles.css").read_text()
    assert "[hidden] { display: none !important; }" in css


def _dataset_evidence(url):
    return {
        "symbol": "BTC/USDT", "timeframe": "1h", "source": "binance_public", "asset_class": "crypto",
        "provider": "Binance public REST", "provider_symbol": "BTCUSDT", "dataset_sha256": "a" * 64,
        "manifest_path": "fixture.json", "source_url": "https://fixture.invalid", "price_unit": "USDT",
        "quote_status": "fixture", "volume_unit": "BTC", "row_count": 1,
        "first_timestamp": NOW, "last_timestamp": NOW, "certification": "local_test_only", "ingested_at": NOW,
    }


def test_b16_migration_empty_downgrade_and_dataset_evidence_is_fail_closed(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text
    from database import Base
    url = f"sqlite:///{tmp_path / 'b16-migration.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("ENABLE_TIMESCALEDB_HYPERTABLES", "false")
    cfg = Config(str(ROOT / "alembic.ini"))
    command.upgrade(cfg, "head")
    engine = create_engine(url)
    try:
        command.downgrade(cfg, "b5a1c3e5f7d9")
        assert "market_candle_datasets_v1" not in inspect(engine).get_table_names()
        command.upgrade(cfg, "head")
        with engine.begin() as connection:
            connection.execute(Base.metadata.tables["market_candle_datasets_v1"].insert(), _dataset_evidence(url))
        with pytest.raises(RuntimeError, match="Downgrade blocked: B16 dataset provenance is retained"):
            command.downgrade(cfg, "b5a1c3e5f7d9")
        assert "market_candle_datasets_v1" in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert connection.execute(text("SELECT COUNT(*) FROM market_candle_datasets_v1")).scalar_one() == 1
        command.downgrade(cfg, "b16f4a9c8e21")
    finally:
        engine.dispose()


def test_b16_upgrade_refuses_to_adopt_preexisting_provenance_table(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text
    url = f"sqlite:///{tmp_path / 'b16-adopt.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("ENABLE_TIMESCALEDB_HYPERTABLES", "false")
    cfg = Config(str(ROOT / "alembic.ini"))
    command.upgrade(cfg, "b5a1c3e5f7d9")
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE market_candle_datasets_v1 (id INTEGER PRIMARY KEY)"))
        with pytest.raises(RuntimeError, match="already exists before its Alembic revision"):
            command.upgrade(cfg, "head")
        assert [column["name"] for column in inspect(engine).get_columns("market_candle_datasets_v1")] == ["id"]
    finally:
        engine.dispose()
