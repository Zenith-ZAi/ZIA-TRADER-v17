"""Populate the persistent development DB only; explicit --apply is required.

No credentials, network collection, synthetic bars, orders or model promotion.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import Settings
from core.historical_catalog import ingest_certified_history
from core.persisted_candles import candle_catalog
from database import MarketCandle
from database_manager import DatabaseManager


def assert_local_development_target(database_url: str) -> None:
    if os.getenv("ENVIRONMENT", "development").strip().lower() in {"prod", "production"}:
        raise SystemExit("B16 ingestion refuses production environment")
    parsed = urlparse(database_url)
    if parsed.scheme.startswith("sqlite"):
        relative = parsed.path.lstrip("/")
        target = Path(relative).resolve()
        if not target.is_relative_to((ROOT / "data").resolve()):
            raise SystemExit("B16 ingestion accepts SQLite under project data only")
    elif parsed.scheme.startswith("postgresql"):
        if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise SystemExit("B16 ingestion accepts loopback PostgreSQL only")
    else:
        raise SystemExit("unsupported database target")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="required for DB writes")
    parser.add_argument("--database-url", default=None, help="local override; never printed")
    parser.add_argument("--evidence", default="docs/evidence/b16/ingestion.json")
    args = parser.parse_args(argv)
    settings = Settings()
    if settings.ENVIRONMENT in {"prod", "production"}:
        raise SystemExit("B16 ingestion refuses production settings")
    url = args.database_url or settings.DATABASE_URL
    assert_local_development_target(url)
    db = DatabaseManager(url)
    print(f"target_dialect={db.engine.dialect.name} environment={settings.ENVIRONMENT}")
    if not args.apply:
        print("DRY_RUN: hashes/rows validated by ingestion function only when applying; no writes")
        return 0
    db.create_tables()
    report = ingest_certified_history(db)
    with db.SessionLocal() as session:
        count = session.execute(select(func.count()).select_from(MarketCandle)).scalar_one()
    report.update({"environment": settings.ENVIRONMENT, "database_dialect": db.engine.dialect.name,
                   "market_candles_total": count, "production_blocked": True,
                   "finished_at": datetime.now(timezone.utc).isoformat(),
                   "catalog": candle_catalog(db)})
    evidence = Path(args.evidence)
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"rows_validated": [item["rows_validated"] for item in report["datasets"]],
                      "total": count, "evidence": str(evidence), "orders_sent": 0}))
    db.engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
