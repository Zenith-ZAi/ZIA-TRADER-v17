"""Baselines e skill de Brier para problemas multiclasses (sell/hold/buy).

Motivação: um limiar absoluto de Brier não é comparável entre problemas. Para três
classes, o pior caso é 2,0 e o baseline "sem informação" (uniforme) é 2/3 ≈ 0,667.
Um limiar de 0,2 exigiria probabilidades médias em torno de (0,9; 0,05; 0,05), o que
não existe em direção de preço horária. A métrica correta é o *skill* relativo a um
baseline declarado, que é adimensional e comparável entre ativos e horizontes.

Este módulo não altera nenhum gate por si: apenas mede.
"""
from __future__ import annotations

import numpy as np

N_CLASSES = 3


def uniform_brier(n_classes: int = N_CLASSES) -> float:
    """Brier de um preditor uniforme: 1 - 1/n."""
    if n_classes < 2:
        raise ValueError("n_classes deve ser >= 2")
    return float(1.0 - 1.0 / n_classes)


def climatology_brier(priors: np.ndarray | list[float]) -> float:
    """Brier de um preditor que sempre emite as probabilidades *a priori* (climatologia)."""
    values = np.asarray(priors, dtype=float).reshape(-1)
    if values.size < 2 or not np.isfinite(values).all() or (values < 0).any():
        raise ValueError("priors inválidos")
    if not np.isclose(values.sum(), 1.0, atol=1e-6):
        raise ValueError("priors precisam somar 1")
    return float(1.0 - np.sum(values ** 2))


def label_priors(y_true: np.ndarray, n_classes: int = N_CLASSES) -> np.ndarray:
    """Distribuição empírica das classes, com zeros explícitos para classes ausentes."""
    truth = np.asarray(y_true, dtype=int).reshape(-1)
    if truth.size == 0:
        raise ValueError("y_true vazio")
    counts = np.bincount(truth, minlength=n_classes).astype(float)
    return counts / counts.sum()


def brier_skill_score(brier: float, baseline_brier: float) -> float:
    """1 - Brier/baseline. Positivo significa melhor que o baseline; 0 é ausência de skill."""
    if not np.isfinite(brier) or not np.isfinite(baseline_brier):
        raise ValueError("brier e baseline precisam ser finitos")
    if baseline_brier <= 0:
        raise ValueError("baseline_brier deve ser positivo")
    return float(1.0 - float(brier) / float(baseline_brier))
