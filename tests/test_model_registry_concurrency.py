"""Concorrência do registry sob PostgreSQL.

Estes testes exigem `TEST_DATABASE_URL` apontando para PostgreSQL real: locks
`FOR UPDATE` e `pg_advisory_xact_lock` não têm equivalente em SQLite, então
executar em SQLite daria falsa confiança. Sem a variável, são SKIPPED e o gate
de concorrência permanece explicitamente bloqueado.
"""
from __future__ import annotations

import os
import threading
import uuid

import pytest

from database import ModelMetric, ModelRegistry
from database_manager import DatabaseManager
from learning.model_registry import ModelRegistryStore
from sqlalchemy.orm import Session

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="TEST_DATABASE_URL não configurada; concorrência do registry exige PostgreSQL",
)

_METRICS = {
    "validation": {"directional_accuracy": 0.55, "net_return_sum": 0.02},
    "test": {"directional_accuracy": 0.54, "net_return_sum": 0.01},
    "overfitting": {"overfit": False},
    "walk_forward": {"aggregate": {"model_classification": {"f1_macro": 0.6}}},
}


def _hash(char: str) -> str:
    return char * 64


def _cleanup(manager: DatabaseManager, versions: list[str]) -> None:
    session = manager.SessionLocal()
    try:
        session.query(ModelMetric).filter(ModelMetric.model_version.in_(versions)).delete(
            synchronize_session=False
        )
        session.query(ModelRegistry).filter(ModelRegistry.version.in_(versions)).delete(
            synchronize_session=False
        )
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        manager.engine.dispose()


def _run_pair(first, second) -> list:
    """Executa duas chamadas concorrentes liberadas pelo mesmo instante."""
    barrier = threading.Barrier(2)
    results: list[tuple[str, object]] = [("pending", None), ("pending", None)]

    def wrapper(index: int, call) -> None:
        barrier.wait(timeout=10)
        try:
            results[index] = ("ok", call())
        except Exception as exc:  # noqa: BLE001 - o teste classifica a exceção
            results[index] = ("error", exc)

    threads = [
        threading.Thread(target=wrapper, args=(0, first), daemon=True),
        threading.Thread(target=wrapper, args=(1, second), daemon=True),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "thread de concorrência não terminou"
    return results


def test_concurrent_activation_keeps_single_active_version():
    manager = DatabaseManager(os.environ["TEST_DATABASE_URL"])
    manager.create_tables()
    store = ModelRegistryStore(manager)
    model_name = f"registry-concurrency-{uuid.uuid4().hex}"
    version_a = f"a-{uuid.uuid4().hex}"
    version_b = f"b-{uuid.uuid4().hex}"
    versions = [version_a, version_b]
    try:
        for version, char in ((version_a, "a"), (version_b, "b")):
            store.register(
                model_name=model_name,
                version=version,
                artifact_hash=_hash(char),
                dataset_hash=_hash("d"),
                metrics_oos=_METRICS,
                training_config={"seed": 7},
                status="candidate",
            )

        results = _run_pair(
            lambda: store.activate(version_a),
            lambda: store.activate(version_b),
        )
        assert [state for state, _ in results] == ["ok", "ok"], results

        session = manager.SessionLocal()
        try:
            rows = {
                row.version: row.status
                for row in session.query(ModelRegistry)
                .filter(ModelRegistry.model_name == model_name)
                .all()
            }
        finally:
            session.close()

        active = [version for version, status in rows.items() if status == "active"]
        assert len(active) == 1, f"exatamente uma versão deve ficar ativa: {rows}"
        assert set(rows.values()) <= {"active", "superseded"}, rows
        assert store.active_version(model_name) == active[0]
    finally:
        _cleanup(manager, versions)


def test_concurrent_identical_registration_is_idempotent():
    manager = DatabaseManager(os.environ["TEST_DATABASE_URL"])
    manager.create_tables()
    store = ModelRegistryStore(manager)
    version = f"registry-idem-{uuid.uuid4().hex}"
    versions = [version]
    try:
        kwargs = dict(
            model_name=f"registry-idem-model-{uuid.uuid4().hex}",
            version=version,
            artifact_hash=_hash("c"),
            dataset_hash=_hash("e"),
            metrics_oos=_METRICS,
            training_config={"seed": 11},
            status="candidate",
        )
        results = _run_pair(lambda: store.register(**kwargs), lambda: store.register(**kwargs))
        assert [state for state, _ in results] == ["ok", "ok"], results
        assert {row.version for _, row in results} == {version}

        session = manager.SessionLocal()
        try:
            rows = session.query(ModelRegistry).filter(ModelRegistry.version == version).all()
            metrics = (
                session.query(ModelMetric)
                .filter(ModelMetric.model_version == version)
                .count()
            )
        finally:
            session.close()
        assert len(rows) == 1, "registro concorrente não pode duplicar a versão"
        assert metrics == 5, "métricas da versão não podem ser duplicadas"
    finally:
        _cleanup(manager, versions)


def test_concurrent_conflicting_registration_fails_closed():
    manager = DatabaseManager(os.environ["TEST_DATABASE_URL"])
    manager.create_tables()
    store = ModelRegistryStore(manager)
    version = f"registry-conflict-{uuid.uuid4().hex}"
    versions = [version]
    try:
        model_name = f"registry-conflict-model-{uuid.uuid4().hex}"
        base = dict(
            model_name=model_name,
            version=version,
            dataset_hash=_hash("e"),
            metrics_oos=_METRICS,
            training_config={"seed": 13},
            status="candidate",
        )
        results = _run_pair(
            lambda: store.register(artifact_hash=_hash("1"), **base),
            lambda: store.register(artifact_hash=_hash("2"), **base),
        )
        states = sorted(state for state, _ in results)
        assert states == ["error", "ok"], results
        error = next(value for state, value in results if state == "error")
        assert isinstance(error, ValueError), f"conflito deve falhar com ValueError: {error!r}"
        assert "hashes diferentes" in str(error)

        session = manager.SessionLocal()
        try:
            rows = session.query(ModelRegistry).filter(ModelRegistry.version == version).all()
        finally:
            session.close()
        assert len(rows) == 1
        assert rows[0].artifact_sha256 in {_hash("1"), _hash("2")}
    finally:
        _cleanup(manager, versions)


def _register_with_lost_race(monkeypatch, *, artifact_hash: str, winner_hash: str) -> None:
    """Força a janela real: o perdedor é pausado no INSERT enquanto o vencedor grava.

    Sem isso, duas threads podem simplesmente serializar e o caminho de
    `IntegrityError` nunca é exercitado (falsa confiança).
    """
    manager = DatabaseManager(os.environ["TEST_DATABASE_URL"])
    manager.create_tables()
    store = ModelRegistryStore(manager)
    version = f"registry-race-{uuid.uuid4().hex}"
    model_name = f"registry-race-model-{uuid.uuid4().hex}"
    versions = [version]

    original_flush = Session.flush
    paused = threading.Event()
    release = threading.Event()
    state = {"held": False}
    outcome: dict[str, object] = {}

    def patched_flush(self, *args, **kwargs):
        if not state["held"]:
            state["held"] = True
            paused.set()
            assert release.wait(15), "vencedor não liberou o perdedor"
        return original_flush(self, *args, **kwargs)

    monkeypatch.setattr(Session, "flush", patched_flush)

    def loser() -> None:
        try:
            outcome["result"] = store.register(
                model_name=model_name,
                version=version,
                artifact_hash=artifact_hash,
                dataset_hash=_hash("e"),
                metrics_oos=_METRICS,
                training_config={"seed": 17},
                status="candidate",
            )
            outcome["state"] = "ok"
        except Exception as exc:  # noqa: BLE001 - o teste classifica a exceção
            outcome["state"] = "error"
            outcome["error"] = exc

    thread = threading.Thread(target=loser, daemon=True)
    try:
        thread.start()
        assert paused.wait(15), "perdedor não alcançou o INSERT"

        winner = store.register(
            model_name=model_name,
            version=version,
            artifact_hash=winner_hash,
            dataset_hash=_hash("e"),
            metrics_oos=_METRICS,
            training_config={"seed": 17},
            status="candidate",
        )
        assert winner.version == version

        release.set()
        thread.join(timeout=30)
        assert not thread.is_alive(), "perdedor não terminou"

        session = manager.SessionLocal()
        try:
            rows = session.query(ModelRegistry).filter(ModelRegistry.version == version).all()
            metrics = session.query(ModelMetric).filter(ModelMetric.model_version == version).count()
        finally:
            session.close()

        assert len(rows) == 1, "corrida não pode duplicar a versão"
        assert metrics == 5, "corrida não pode duplicar métricas"

        if outcome["state"] == "ok":
            assert outcome["result"].version == version
            assert outcome["result"].artifact_sha256 == winner_hash
        else:
            assert isinstance(outcome["error"], ValueError), (
                f"conflito de corrida deve ser ValueError, não {type(outcome['error']).__name__}: "
                f"{outcome['error']!r}"
            )
            assert "hashes diferentes" in str(outcome["error"])
    finally:
        release.set()
        thread.join(timeout=5)
        _cleanup(manager, versions)


def test_lost_race_with_same_hashes_returns_existing_row(monkeypatch):
    _register_with_lost_race(monkeypatch, artifact_hash=_hash("9"), winner_hash=_hash("9"))


def test_lost_race_with_different_hashes_raises_value_error(monkeypatch):
    _register_with_lost_race(monkeypatch, artifact_hash=_hash("8"), winner_hash=_hash("7"))


def test_concurrent_activate_and_rollback_never_leaves_two_active():
    """Promoção e rollback do mesmo modelo precisam serializar (B7).

    Sem o advisory lock em `mark_rollback`, um `activate` concorrente pode
    sobrescrever a versão restaurada e deixar duas versões ativas.
    """
    manager = DatabaseManager(os.environ["TEST_DATABASE_URL"])
    manager.create_tables()
    store = ModelRegistryStore(manager)
    model_name = f"registry-rollback-{uuid.uuid4().hex}"
    version_a = f"a-{uuid.uuid4().hex}"
    version_b = f"b-{uuid.uuid4().hex}"
    version_c = f"c-{uuid.uuid4().hex}"
    versions = [version_a, version_b, version_c]
    try:
        for version, char in ((version_a, "a"), (version_b, "b"), (version_c, "c")):
            store.register(
                model_name=model_name,
                version=version,
                artifact_hash=_hash(char),
                dataset_hash=_hash("d"),
                metrics_oos=_METRICS,
                training_config={"seed": 21},
                status="candidate",
            )
        store.activate(version_c)
        store.activate(version_a)
        assert store.active_version(model_name) == version_a

        results = _run_pair(
            lambda: store.activate(version_b),
            lambda: store.mark_rollback(version_a, version_c),
        )
        for state, value in results:
            if state == "error":
                assert isinstance(value, ValueError), f"falha deve ser ValueError: {value!r}"

        session = manager.SessionLocal()
        try:
            rows = {
                row.version: row.status
                for row in session.query(ModelRegistry)
                .filter(ModelRegistry.model_name == model_name)
                .all()
            }
        finally:
            session.close()

        active = [version for version, status in rows.items() if status == "active"]
        assert len(active) == 1, f"exatamente uma versão ativa após corrida: {rows}"
        assert active[0] == version_b, f"promoção vencedora deve ser {version_b}: {rows}"
        assert rows[version_a] in {"superseded", "drift_hold"}, rows
        assert set(rows.values()) <= {"active", "superseded", "drift_hold"}, rows
        assert store.active_version(model_name) == version_b
    finally:
        _cleanup(manager, versions)
