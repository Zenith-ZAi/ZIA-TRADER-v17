"""Dataset OHLCV sintético e determinístico (B6 — pré-requisito de treino).

Objetivo: exercitar o caminho real de treino/validação/promoção sem depender do
dataset autorizado do B1. **Não é evidência de performance de mercado** — serve
para provar que o pipeline executa, é reprodutível e respeita os gates.

Propriedades garantidas:

- mesma `seed` e mesmos parâmetros → bytes idênticos (fingerprint SHA-256);
- índice UTC, frequência fixa, sem gaps e sem duplicatas;
- candles fechados com `low <= min(open, close) <= max(open, close) <= high`;
- preços estritamente positivos, sem NaN/infinito;
- regimes de volatilidade e deriva alternados, para não gerar série degenerada.

O gerador é intencionalmente simples (random walk log-normal com regimes). Um
dataset sintético nunca deve ser promovido a produção: o registry só aceita
promoção com as métricas OOS reais exigidas pelo pipeline.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np
import pandas as pd

__all__ = [
    "generate_synthetic_ohlcv",
    "write_synthetic_csv",
    "synthetic_fingerprint",
    "SYNTHETIC_SOURCE_TAG",
]

SYNTHETIC_SOURCE_TAG = "synthetic://zia-b6"
_COLUMNS = ("open", "high", "low", "close", "volume")


def generate_synthetic_ohlcv(
    rows: int = 1500,
    *,
    seed: int = 42,
    timeframe: str = "1h",
    start: str = "2026-01-01T00:00:00Z",
    base_price: float = 60_000.0,
    annual_volatility: float = 0.55,
    regime_cycles: int = 4,
) -> pd.DataFrame:
    """Gera OHLCV sintético determinístico com índice UTC sem gaps."""
    if rows < 200:
        raise ValueError("rows precisa ser >= 200 para o pipeline de features")
    if seed < 0:
        raise ValueError("seed deve ser não negativo")
    if base_price <= 0 or annual_volatility <= 0:
        raise ValueError("base_price e annual_volatility precisam ser positivos")
    if regime_cycles < 1:
        raise ValueError("regime_cycles precisa ser >= 1")

    index = pd.date_range(start=start, periods=rows, freq=timeframe, tz="UTC")
    step_hours = (index[1] - index[0]).total_seconds() / 3600.0
    bars_per_year = (365.0 * 24.0) / step_hours

    rng = np.random.default_rng(seed)
    position = np.linspace(0.0, regime_cycles * 2.0 * math.pi, rows, endpoint=False)

    # Deriva e volatilidade variam por regime; a média da deriva é ~0 para não
    # produzir tendência artificial que infle as métricas.
    drift = 0.45 * annual_volatility / math.sqrt(bars_per_year) * np.sin(position)
    vol_multiplier = 0.65 + 0.55 * (1.0 + np.sin(position + math.pi / 3.0)) / 2.0
    sigma = annual_volatility / math.sqrt(bars_per_year) * vol_multiplier

    shocks = rng.standard_normal(rows)
    log_returns = drift + sigma * shocks
    close = base_price * np.exp(np.cumsum(log_returns))

    # Abertura = fechamento anterior (com pequeno gap intrabar nulo: candles contíguos).
    open_price = np.empty(rows)
    open_price[0] = base_price
    open_price[1:] = close[:-1]

    # Wick proporcional à volatilidade da barra, sempre para fora do corpo.
    wick_scale = np.abs(close - open_price) + close * sigma * 0.35
    upper_wick = np.abs(rng.standard_normal(rows)) * wick_scale * 0.5
    lower_wick = np.abs(rng.standard_normal(rows)) * wick_scale * 0.5

    high = np.maximum(open_price, close) + upper_wick
    low = np.minimum(open_price, close) - lower_wick
    low = np.maximum(low, close * 0.5)  # nunca negativo nem absurdo

    volume = (
        1_000.0
        * (1.0 + 2.0 * np.abs(log_returns) / max(sigma.mean(), 1e-12))
        * (0.8 + 0.4 * rng.random(rows))
    )

    frame = pd.DataFrame(
        {
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.round(volume, 8),
        },
        index=index,
    )
    frame.index.name = "timestamp"
    return frame


def write_synthetic_csv(path: str | Path, **kwargs) -> Path:
    """Grava o dataset no formato aceito por `load_ohlcv` (timestamp + OHLCV)."""
    frame = generate_synthetic_ohlcv(**kwargs)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    out = frame.copy()
    out.insert(0, "timestamp", out.index)
    out.to_csv(destination, index=False, float_format="%.10f")
    return destination


def synthetic_fingerprint(frame: pd.DataFrame) -> str:
    """SHA-256 canônico do dataset: mesma seed → mesmo fingerprint."""
    out = frame.copy()
    out.insert(0, "timestamp", pd.to_datetime(out.index, utc=True).strftime("%Y-%m-%dT%H:%M:%SZ"))
    payload = out.to_csv(index=False, float_format="%.10f").encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
