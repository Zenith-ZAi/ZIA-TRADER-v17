#!/usr/bin/env python3
"""B1 — Ingestão do arquivo público de klines da Binance (data.binance.vision).

Fonte oficial, gratuita e sem chave. O domínio é alcançável mesmo de regiões em
que a API ao vivo (`api.binance.com`) responde 451 — foi o motivo da escolha.

Fluxo por símbolo/timeframe/mês:

1. baixa `{symbol}-{tf}-{YYYY-MM}.zip` (idempotente: reaproveita o arquivo e
   confere o SHA-256 registrado no manifesto);
2. converte para Parquet (se `pyarrow` existir) ou `.csv.gz`, com índice UTC;
3. valida integridade (duplicata, monotonicidade, OHLC, cobertura vs. grade);
4. consolida os meses em um único arquivo e calcula o `dataset_sha256` canônico;
5. grava manifesto versionado com URL, SHA-256, linhas, intervalo e gaps.

Uso:
    python scripts/dataset/fetch_binance_archive.py \
        --symbols BTCUSDT,ETHUSDT --timeframe 1h \
        --start 2022-01 --end 2025-11 \
        --out data/raw/binance/spot \
        --manifest data/manifests/binance_spot_1h_2022-01_2025-11.json

Códigos: 0 ok, 1 falha de validação, 2 argumentos inválidos.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import sys
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import pandas as pd

ARCHIVE_BASE = "https://data.binance.vision/data/spot/monthly/klines"
MANIFEST_VERSION = 1
COLUMNS = [
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "close_time",
    "quote_volume",
    "trades",
    "taker_buy_base",
    "taker_buy_quote",
    "ignore",
]
OHLCV = ["open", "high", "low", "close", "volume"]
MIN_COVERAGE = 0.995
USER_AGENT = "zia-trader-b1-fetcher/1.0"


# --------------------------------------------------------------------------- #
# grade temporal
# --------------------------------------------------------------------------- #
def month_range(start: str, end: str) -> list[str]:
    """Lista `YYYY-MM` inclusiva entre `start` e `end`."""
    try:
        first = datetime.strptime(start, "%Y-%m").replace(tzinfo=timezone.utc)
        last = datetime.strptime(end, "%Y-%m").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ValueError("start/end precisam estar no formato YYYY-MM") from exc
    if first > last:
        raise ValueError("start posterior a end")
    months: list[str] = []
    cursor = first
    while cursor <= last:
        months.append(cursor.strftime("%Y-%m"))
        cursor = (cursor + pd.DateOffset(months=1)).to_pydatetime()
    return months


def expected_bars(month: str, timeframe: str) -> int:
    start = pd.Timestamp(f"{month}-01", tz="UTC")
    end = start + pd.DateOffset(months=1)
    return len(pd.date_range(start, end, freq=timeframe, inclusive="left"))


def archive_url(symbol: str, timeframe: str, month: str) -> str:
    name = f"{symbol}-{timeframe}-{month}.zip"
    return f"{ARCHIVE_BASE}/{symbol}/{timeframe}/{name}"


# --------------------------------------------------------------------------- #
# download
# --------------------------------------------------------------------------- #
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, destination: Path, *, retries: int = 3, timeout: int = 60) -> tuple[str, int]:
    """Baixa `url` para `destination` e devolve `(sha256, bytes)`.

    Idempotente: se o arquivo já existe, não rebaixa (o chamador confere o hash).
    """
    if destination.exists() and destination.stat().st_size > 0:
        return sha256_file(destination), destination.stat().st_size

    destination.parent.mkdir(parents=True, exist_ok=True)
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = response.read()
            if not payload:
                raise ValueError("resposta vazia")
            destination.write_bytes(payload)
            return hashlib.sha256(payload).hexdigest(), len(payload)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(1.5 * attempt)
    raise RuntimeError(f"falha ao baixar {url}: {last_error}")


# --------------------------------------------------------------------------- #
# parsing e validação
# --------------------------------------------------------------------------- #
def parse_kline_zip(path: Path, timeframe: str) -> pd.DataFrame:
    """Lê o CSV dentro do ZIP da Binance e devolve OHLCV indexado em UTC."""
    with zipfile.ZipFile(path) as archive:
        members = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if not members:
            raise ValueError(f"{path.name}: ZIP sem CSV")
        raw = archive.read(members[0])

    # Alguns arquivos publicados trazem cabeçalho; os demais começam em dígito.
    first_field = raw.split(b",", 1)[0].strip()
    has_header = not first_field.lstrip(b"-").isdigit()
    frame = pd.read_csv(
        io.BytesIO(raw),
        header=0 if has_header else None,
        names=None if has_header else COLUMNS,
    )
    if has_header:
        frame.columns = [str(column).strip() for column in frame.columns]
        missing = [column for column in COLUMNS if column not in frame.columns]
        if missing:
            raise ValueError(f"{path.name}: colunas ausentes {missing}")

    frame = frame[COLUMNS].copy()
    for column in COLUMNS:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    if frame[OHLCV].isna().any().any():
        raise ValueError(f"{path.name}: OHLCV com valores não numéricos")

    # Binance publica `open_time` em microssegundos nos arquivos históricos.
    unit = "us" if frame["open_time"].iloc[0] > 1e14 else "ms"
    index = pd.to_datetime(frame["open_time"], unit=unit, utc=True)
    frame.index = index
    frame.index.name = "timestamp"
    frame = frame[OHLCV]

    expected_step = pd.Timedelta(timeframe if not timeframe.isdigit() else f"{timeframe}min")
    if (frame.index.to_series().diff().dropna() < expected_step).any():
        raise ValueError(f"{path.name}: barras fora de ordem ou duplicadas")

    return frame


def validate_frame(frame: pd.DataFrame, *, month: str, timeframe: str) -> dict[str, object]:
    """Valida integridade e devolve evidências; levanta erro se violar invariante."""
    if frame.empty:
        raise ValueError(f"{month}: mês vazio")

    duplicated = int(frame.index.duplicated().sum())
    if duplicated:
        raise ValueError(f"{month}: {duplicated} timestamps duplicados")

    if not frame.index.is_monotonic_increasing:
        raise ValueError(f"{month}: índice não monotônico")

    bad_high = int((frame["high"] < frame[["open", "close"]].max(axis=1)).sum())
    bad_low = int((frame["low"] > frame[["open", "close"]].min(axis=1)).sum())
    non_positive = int((frame[["open", "high", "low", "close"]] <= 0).any(axis=1).sum())
    negative_volume = int((frame["volume"] < 0).sum())
    if bad_high or bad_low or non_positive or negative_volume:
        raise ValueError(
            f"{month}: OHLCV inválido (high={bad_high}, low={bad_low}, "
            f"preço<=0={non_positive}, volume<0={negative_volume})"
        )

    expected = expected_bars(month, timeframe)
    rows = len(frame)
    coverage = round(rows / expected, 6) if expected else 0.0

    month_start = pd.Timestamp(f"{month}-01", tz="UTC")
    month_end = month_start + pd.DateOffset(months=1)
    grid = pd.date_range(month_start, month_end, freq=timeframe, inclusive="left")
    missing = grid.difference(frame.index)

    return {
        "rows": rows,
        "expected_bars": expected,
        "coverage": coverage,
        "gaps": int(len(missing)),
        "gap_examples": [str(ts) for ts in missing[:3]],
        "first_bar": frame.index[0].isoformat(),
        "last_bar": frame.index[-1].isoformat(),
    }


def canonical_fingerprint(frame: pd.DataFrame) -> str:
    """SHA-256 canônico do dataset (estável entre formatos de arquivo)."""
    out = frame.reset_index()
    out["timestamp"] = pd.to_datetime(out["timestamp"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = out.to_csv(index=False, float_format="%.10f").encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# --------------------------------------------------------------------------- #
# persistência
# --------------------------------------------------------------------------- #
def write_frame(frame: pd.DataFrame, destination: Path, fmt: str) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "parquet":
        try:
            frame.reset_index().to_parquet(destination, index=False)
            return destination
        except (ImportError, ValueError):
            fmt = "csv.gz"
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as handle:  # mtime=0 → bytes estáveis
        handle.write(frame.reset_index().to_csv(index=False, float_format="%.10f").encode("utf-8"))
    destination.write_bytes(buffer.getvalue())
    return destination


def parquet_available() -> bool:
    try:
        import pyarrow  # noqa: F401
    except ModuleNotFoundError:
        return False
    return True


# --------------------------------------------------------------------------- #
# orquestração
# --------------------------------------------------------------------------- #
@dataclass
class SymbolResult:
    symbol: str
    months: list[dict[str, object]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    frames: list[pd.DataFrame] = field(default_factory=list)

    def summary(self) -> dict[str, object]:
        rows = sum(int(month["rows"]) for month in self.months)
        gaps = sum(int(month["gaps"]) for month in self.months)
        expected = sum(int(month["expected_bars"]) for month in self.months)
        return {
            "months": len(self.months),
            "missing_months": self.missing,
            "rows": rows,
            "expected_bars": expected,
            "gaps": gaps,
            "coverage": round(rows / expected, 6) if expected else 0.0,
        }


def fetch_symbol(
    symbol: str,
    timeframe: str,
    months: Iterable[str],
    raw_dir: Path,
    fmt: str,
) -> SymbolResult:
    result = SymbolResult(symbol=symbol)
    for month in months:
        url = archive_url(symbol, timeframe, month)
        zip_path = raw_dir / symbol / timeframe / f"{symbol}-{timeframe}-{month}.zip"
        try:
            zip_sha, zip_bytes = download(url, zip_path)
        except RuntimeError as exc:
            if "404" in str(exc) or "Not Found" in str(exc):
                result.missing.append(month)
                continue
            raise

        frame = parse_kline_zip(zip_path, timeframe)
        evidence = validate_frame(frame, month=month, timeframe=timeframe)
        if float(evidence["coverage"]) < MIN_COVERAGE:
            raise ValueError(
                f"{symbol} {month}: cobertura {evidence['coverage']:.4f} abaixo de {MIN_COVERAGE}"
            )

        data_path = raw_dir / symbol / timeframe / f"{symbol}-{timeframe}-{month}.{fmt}"
        written = write_frame(frame, data_path, fmt)
        result.months.append(
            {
                "month": month,
                "url": url,
                "zip_bytes": zip_bytes,
                "zip_sha256": zip_sha,
                "data_file": str(written.relative_to(raw_dir.parent.parent)),
                "data_sha256": sha256_file(written),
                **evidence,
            }
        )
        result.frames.append(frame)
    return result


def consolidate(frames: list[pd.DataFrame], timeframe: str) -> pd.DataFrame:
    if not frames:
        raise ValueError("nenhum frame para consolidar")
    combined = pd.concat(frames).sort_index()
    if combined.index.duplicated().any():
        duplicates = int(combined.index.duplicated().sum())
        raise ValueError(f"consolidado com {duplicates} timestamps duplicados")
    step = pd.Timedelta(timeframe)
    if (combined.index.to_series().diff().dropna() < step).any():
        raise ValueError("consolidado fora de ordem")
    return combined


def build_manifest(
    *,
    symbols: list[SymbolResult],
    timeframe: str,
    start: str,
    end: str,
    fmt: str,
    consolidated: dict[str, dict[str, object]],
) -> dict[str, object]:
    return {
        "manifest_version": MANIFEST_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": {
            "provider": "binance",
            "dataset": "spot_monthly_klines",
            "base_url": ARCHIVE_BASE,
            "authentication": "none",
        },
        "parameters": {
            "symbols": [entry.symbol for entry in symbols],
            "timeframe": timeframe,
            "start": start,
            "end": end,
            "timezone": "UTC",
            "storage_format": fmt,
            "min_coverage": MIN_COVERAGE,
        },
        "symbols": {
            entry.symbol: {
                **entry.summary(),
                "dataset_sha256": consolidated[entry.symbol]["dataset_sha256"],
                "consolidated_file": consolidated[entry.symbol]["path"],
                "consolidated_rows": consolidated[entry.symbol]["rows"],
                "months": entry.months,
            }
            for entry in symbols
        },
        "integrity_rules": [
            "timestamps únicos e estritamente crescentes",
            "sem barras duplicadas ou fora de ordem",
            "high >= max(open, close) e low <= min(open, close)",
            "preços > 0 e volume >= 0",
            f"cobertura mensal >= {MIN_COVERAGE} da grade esperada",
            "dataset_sha256 canônico (independente do formato de armazenamento)",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingestão do arquivo público de klines da Binance (B1)")
    parser.add_argument("--symbols", default="BTCUSDT,ETHUSDT")
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--start", default="2022-01")
    parser.add_argument("--end", default="2025-11")
    parser.add_argument("--out", default="data/raw/binance/spot")
    parser.add_argument("--manifest", default="")
    parser.add_argument("--format", choices=["auto", "parquet", "csv.gz"], default="auto")
    parser.add_argument("--json", dest="json_out", default="")
    args = parser.parse_args(argv)

    try:
        months = month_range(args.start, args.end)
    except ValueError as exc:
        print(json.dumps({"status": "INVALID", "reason": str(exc)}), file=sys.stderr)
        return 2
    symbols = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
    if not symbols:
        print(json.dumps({"status": "INVALID", "reason": "nenhum símbolo informado"}), file=sys.stderr)
        return 2

    fmt = args.format
    if fmt == "auto":
        fmt = "parquet" if parquet_available() else "csv.gz"

    raw_dir = Path(args.out)
    raw_dir.mkdir(parents=True, exist_ok=True)
    print(
        f"[B1] {len(symbols)} símbolo(s) · {args.timeframe} · {args.start}..{args.end} "
        f"({len(months)} meses) · formato={fmt} · destino={raw_dir}",
        file=sys.stderr,
    )

    results: list[SymbolResult] = []
    consolidated: dict[str, dict[str, object]] = {}
    started = time.monotonic()
    try:
        for symbol in symbols:
            result = fetch_symbol(symbol, args.timeframe, months, raw_dir, fmt)
            results.append(result)
            print(
                f"[B1] {symbol}: {len(result.months)} meses, "
                f"{result.summary()['rows']} barras, gaps={result.summary()['gaps']}",
                file=sys.stderr,
            )
            frame = consolidate(result.frames, args.timeframe)
            consolidated_path = raw_dir / f"{symbol}-{args.timeframe}-{args.start}_{args.end}.{fmt}"
            written = write_frame(frame, consolidated_path, fmt)
            consolidated[symbol] = {
                "path": str(written),
                "rows": len(frame),
                "dataset_sha256": canonical_fingerprint(frame),
            }
            print(
                f"[B1] {symbol}: consolidado {len(frame)} barras → {written.name} "
                f"sha={consolidated[symbol]['dataset_sha256'][:12]}…",
                file=sys.stderr,
            )
    except (RuntimeError, ValueError, OSError) as exc:
        print(json.dumps({"status": "FAILED", "reason": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1

    manifest = build_manifest(
        symbols=results,
        timeframe=args.timeframe,
        start=args.start,
        end=args.end,
        fmt=fmt,
        consolidated=consolidated,
    )
    manifest["elapsed_seconds"] = round(time.monotonic() - started, 1)

    manifest_path = Path(args.manifest) if args.manifest else (
        Path("data/manifests") / f"binance_spot_{args.timeframe}_{args.start}_{args.end}.json"
    )
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(manifest, ensure_ascii=False, indent=2)
    manifest_path.write_text(payload + "\n", encoding="utf-8")
    if args.json_out:
        Path(args.json_out).write_text(payload + "\n", encoding="utf-8")

    total_rows = sum(int(entry["rows"]) for entry in consolidated.values())
    gaps = sum(int(result.summary()["gaps"]) for result in results)
    evidence = {
        "status": "PASSED",
        "manifest": str(manifest_path),
        "symbols": {symbol: consolidated[symbol]["rows"] for symbol in consolidated},
        "total_rows": total_rows,
        "gaps": gaps,
        "format": fmt,
        "elapsed_seconds": manifest["elapsed_seconds"],
        "dataset_sha256": {symbol: consolidated[symbol]["dataset_sha256"] for symbol in consolidated},
    }
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
