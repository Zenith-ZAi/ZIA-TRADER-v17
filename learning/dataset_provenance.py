"""Certificação de proveniência para treino B6 com dados de mercado reais.

O manifesto B1 é a autoridade: ele amarra cada ZIP, cada arquivo consolidado e o
fingerprint canônico ao dataset. Este módulo não aceita dataset sintético como
certificação de mercado; ele falha fechado quando o hash, o símbolo, o timeframe
ou a integridade OHLCV não conferem.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from ai.train_ensemble import load_ohlcv
from core.dataset_integrity import sha256_file, validate_ohlcv


class DatasetProvenanceError(ValueError):
    """O dataset não é um B1 real, íntegro e verificável."""


@dataclass(frozen=True)
class DatasetProvenance:
    provider: str
    dataset: str
    base_url: str
    symbol: str
    timeframe: str
    path: str
    manifest_path: str
    manifest_sha256: str
    dataset_sha256: str
    file_sha256: str
    rows: int
    expected_rows: int
    gaps: int
    coverage: float
    first_timestamp: str
    last_timestamp: str
    min_coverage: float
    real_market_certified: bool = True
    certification: str = "binance_public_archive_b1"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def canonical_fingerprint(frame: pd.DataFrame) -> str:
    """Mesmo fingerprint canônico usado pela ingestão B1.

    É independente do formato de arquivo e cobre timestamp + OHLCV, com UTC e
    dez casas decimais, exatamente como o manifesto B1.
    """
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise DatasetProvenanceError("frame vazio para fingerprint")
    normalized = frame.copy()
    if "timestamp" not in normalized.columns:
        normalized = normalized.reset_index()
    if "timestamp" not in normalized.columns and len(normalized.columns):
        normalized = normalized.rename(columns={normalized.columns[0]: "timestamp"})
    if "timestamp" not in normalized.columns:
        raise DatasetProvenanceError("frame sem coluna timestamp")
    normalized["timestamp"] = pd.to_datetime(normalized["timestamp"], utc=True).dt.strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    columns = ["timestamp", "open", "high", "low", "close", "volume"]
    missing = [column for column in columns if column not in normalized.columns]
    if missing:
        raise DatasetProvenanceError(f"frame sem colunas canônicas: {missing}")
    payload = normalized[columns].to_csv(index=False, float_format="%.10f").encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise DatasetProvenanceError(message)


def load_b1_dataset(
    dataset_path: str | Path,
    manifest_path: str | Path,
    symbol: str,
    *,
    min_coverage: float = 0.995,
    require_closed: bool = True,
) -> tuple[pd.DataFrame, DatasetProvenance]:
    """Carrega e certifica um consolidado B1; retorna frame e proveniência."""
    dataset = Path(dataset_path)
    manifest_file = Path(manifest_path)
    _require(dataset.is_file(), f"dataset ausente: {dataset}")
    _require(manifest_file.is_file(), f"manifesto ausente: {manifest_file}")
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetProvenanceError(f"manifesto ilegível: {exc}") from exc

    source = manifest.get("source") or {}
    parameters = manifest.get("parameters") or {}
    _require(source.get("provider") == "binance", "provider não é binance")
    _require(source.get("dataset") == "spot_monthly_klines", "dataset não é spot_monthly_klines")
    _require(str(source.get("base_url", "")).startswith("https://data.binance.vision/"), "base_url não autorizada")
    _require(source.get("authentication") == "none", "fonte exige autenticação inesperada")
    _require(symbol in (parameters.get("symbols") or []), f"símbolo {symbol} não consta no manifesto")
    timeframe = str(parameters.get("timeframe") or "")
    _require(timeframe in {"1h", "15m", "1m", "5m", "4h", "1d"}, f"timeframe inválido: {timeframe}")
    _require(parameters.get("timezone") == "UTC", "timezone do manifesto não é UTC")

    symbol_entry = (manifest.get("symbols") or {}).get(symbol)
    _require(isinstance(symbol_entry, dict), f"símbolo {symbol} sem entrada no manifesto")
    declared_hash = str(symbol_entry.get("dataset_sha256") or "")
    _require(len(declared_hash) == 64, "dataset_sha256 ausente/inválido no manifesto")

    # O loader ordena o índice para conveniência de runtime; a certificação
    # precisa detectar arquivo fora de ordem antes que esse sort o esconda.
    raw = pd.read_csv(dataset, usecols=["timestamp"])
    raw_index = pd.to_datetime(raw["timestamp"], utc=True, errors="raise")
    _require(raw_index.is_monotonic_increasing, "dataset fora de ordem antes da normalização")
    _require(not raw_index.duplicated().any(), "dataset com timestamps duplicados")

    frame = load_ohlcv(dataset)
    _require(not frame.empty, "dataset vazio")
    _require(isinstance(frame.index, pd.DatetimeIndex), "dataset sem índice temporal")
    if frame.index.tz is None:
        raise DatasetProvenanceError("dataset sem timezone UTC explícita")
    _require(str(frame.index.tz) == "UTC", f"timezone do dataset não é UTC: {frame.index.tz}")
    _require(frame.index.is_unique, "dataset com timestamps duplicados")
    _require(frame.index.is_monotonic_increasing, "dataset fora de ordem")

    integrity = validate_ohlcv(
        frame,
        timeframe=timeframe,
        require_closed=require_closed,
        reject_gaps=False,
        min_coverage=min_coverage,
    )
    actual_hash = canonical_fingerprint(frame)
    _require(actual_hash == declared_hash, "hash canônico diverge do manifesto B1")
    _require(int(symbol_entry.get("rows", -1)) == len(frame), "número de barras diverge do manifesto")
    _require(int(symbol_entry.get("gaps", -1)) == int(integrity["gaps"]), "gaps divergem do manifesto")
    declared_coverage = float(symbol_entry.get("coverage", 0.0))
    _require(abs(declared_coverage - float(integrity["coverage_ratio"])) <= 1e-6, "cobertura diverge do manifesto")
    _require(declared_coverage >= min_coverage, "cobertura abaixo do mínimo B1")
    _require(
        str(symbol_entry.get("consolidated_rows", -1)) == str(len(frame)),
        "consolidated_rows diverge do manifesto",
    )
    _require(
        pd.Timestamp(symbol_entry.get("first_bar") or integrity["first_timestamp"], tz="UTC")
        == frame.index[0],
        "primeira barra diverge do manifesto",
    )
    _require(
        pd.Timestamp(symbol_entry.get("last_bar") or integrity["last_timestamp"], tz="UTC")
        == frame.index[-1],
        "última barra diverge do manifesto",
    )

    return frame, DatasetProvenance(
        provider=str(source["provider"]),
        dataset=str(source["dataset"]),
        base_url=str(source["base_url"]),
        symbol=symbol,
        timeframe=timeframe,
        path=str(dataset.resolve()),
        manifest_path=str(manifest_file.resolve()),
        manifest_sha256=sha256_file(manifest_file),
        dataset_sha256=actual_hash,
        file_sha256=sha256_file(dataset),
        rows=len(frame),
        expected_rows=int(integrity["expected_rows"]),
        gaps=int(integrity["gaps"]),
        coverage=float(integrity["coverage_ratio"]),
        first_timestamp=frame.index[0].isoformat(),
        last_timestamp=frame.index[-1].isoformat(),
        min_coverage=float(min_coverage),
    )
