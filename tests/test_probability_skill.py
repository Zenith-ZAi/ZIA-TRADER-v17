"""Testes do skill de Brier e da integração aditiva em probability_metrics."""
from __future__ import annotations

import numpy as np
import pytest

from learning.model_validation import probability_metrics
from learning.probability_skill import (
    brier_skill_score,
    climatology_brier,
    label_priors,
    uniform_brier,
)
from learning.training_pipeline import train_oos


def test_uniform_brier_tres_classes():
    assert uniform_brier(3) == pytest.approx(2.0 / 3.0)
    assert uniform_brier(2) == pytest.approx(0.5)


def test_climatology_brier_igual_um_menos_soma_dos_quadrados():
    priors = [0.426, 0.166, 0.408]
    assert climatology_brier(priors) == pytest.approx(1.0 - sum(value ** 2 for value in priors))


def test_climatology_brier_rejeita_priors_invalidos():
    with pytest.raises(ValueError):
        climatology_brier([0.5, 0.2, 0.1])
    with pytest.raises(ValueError):
        climatology_brier([-0.1, 0.6, 0.5])
    with pytest.raises(ValueError):
        climatology_brier([1.0])


def test_brier_skill_score_sinal_e_limites():
    assert brier_skill_score(0.60, 0.6667) == pytest.approx(1.0 - 0.60 / 0.6667)
    assert brier_skill_score(0.70, 0.6667) < 0.0
    with pytest.raises(ValueError):
        brier_skill_score(0.6, 0.0)


def test_label_priors_preserva_classes_ausentes():
    priors = label_priors(np.array([0, 0, 2, 2]))
    assert priors.tolist() == [0.5, 0.0, 0.5]


def test_probability_metrics_adiciona_skill_sem_quebrar_campos_legados():
    truth = np.array([0, 1, 2, 2, 0, 1])
    probs = np.array([
        [0.7, 0.2, 0.1],
        [0.2, 0.6, 0.2],
        [0.1, 0.2, 0.7],
        [0.3, 0.3, 0.4],
        [0.5, 0.3, 0.2],
        [0.2, 0.5, 0.3],
    ])
    report = probability_metrics(truth, probs)
    for key in ("brier_score", "ece", "f1_macro", "reliability_curve", "rows"):
        assert key in report
    assert report["baseline_brier_uniform"] == pytest.approx(2.0 / 3.0)
    assert report["brier_skill_uniform"] == pytest.approx(1.0 - report["brier_score"] / (2.0 / 3.0))
    assert report["reference_priors"] == pytest.approx([1 / 3, 1 / 3, 1 / 3])


def test_probability_metrics_usa_priors_de_referencia_sem_vazamento():
    truth = np.array([0, 0, 2, 2])
    probs = np.array([[0.4, 0.3, 0.3], [0.4, 0.3, 0.3], [0.3, 0.3, 0.4], [0.3, 0.3, 0.4]])
    report = probability_metrics(truth, probs, reference_priors=[0.5, 0.1, 0.4])
    assert report["reference_priors"] == pytest.approx([0.5, 0.1, 0.4])
    assert report["baseline_brier_climatology"] == pytest.approx(1.0 - (0.25 + 0.01 + 0.16))
    with pytest.raises(ValueError):
        probability_metrics(truth, probs, reference_priors=[0.5, 0.5, 0.5])


def test_train_oos_rejeita_min_brier_skill_fora_do_intervalo():
    with pytest.raises(ValueError):
        train_oos("inexistente.csv", min_brier_skill=1.5)
