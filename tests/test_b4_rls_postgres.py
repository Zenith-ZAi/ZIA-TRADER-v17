"""B4 Row Level Security on real PostgreSQL (owner-scoped credentials).

The test creates a dedicated database and a NON-superuser role `zia_b4_app`
because PostgreSQL superusers bypass FORCE RLS. The app role only receives
DML grants, which is what the policies are meant to constrain.
"""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import sessionmaker

import database
from security.db_scope import apply_user_scope

TEST_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="TEST_DATABASE_URL não configurada (RLS exige PostgreSQL)"
)

DB_NAME = "zia_b4_rls"
APP_ROLE = "zia_b4_app"
APP_PASSWORD = "zia_b4_app_password"


def _drop_owned_if_role_exists(conn) -> None:
    exists = conn.execute(
        text("SELECT 1 FROM pg_roles WHERE rolname = :name"), {"name": APP_ROLE}
    ).scalar()
    if exists:
        conn.execute(text(f'DROP OWNED BY "{APP_ROLE}" CASCADE'))


def _admin_url(base: str, database: str) -> str:
    url = make_url(base)
    return url.set(database=database).render_as_string(hide_password=False)


@pytest.fixture(scope="module")
def pg():
    base = TEST_URL
    admin = create_engine(_admin_url(base, "postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)'))
        _drop_owned_if_role_exists(conn)
        conn.execute(text(f'DROP ROLE IF EXISTS "{APP_ROLE}"'))
        conn.execute(text(f'CREATE ROLE "{APP_ROLE}" LOGIN PASSWORD \'{APP_PASSWORD}\''))
        conn.execute(text(f'CREATE DATABASE "{DB_NAME}" OWNER postgres'))

    db_url = _admin_url(base, DB_NAME)
    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    config.set_main_option("script_location", "migrations")
    config.set_main_option("sqlalchemy.url", db_url)
    # migrations/env.py gives DATABASE_URL precedence over alembic.ini, so the
    # dedicated database must be selected through the environment for the run.
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = db_url
    try:
        command.upgrade(config, "head")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous

    # Grants must be issued inside the dedicated database, not in "postgres".
    grant_engine = create_engine(db_url, isolation_level="AUTOCOMMIT")
    with grant_engine.connect() as conn:
        conn.execute(text(f'GRANT USAGE ON SCHEMA public TO "{APP_ROLE}"'))
        conn.execute(
            text(
                f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "{APP_ROLE}"'
            )
        )
        conn.execute(
            text(f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "{APP_ROLE}"')
        )
    grant_engine.dispose()

    app_url = make_url(db_url).set(username=APP_ROLE, password=APP_PASSWORD)
    app_engine = create_engine(app_url.render_as_string(hide_password=False), pool_pre_ping=True)
    yield app_engine
    app_engine.dispose()
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)'))
        _drop_owned_if_role_exists(conn)
        conn.execute(text(f'DROP ROLE IF EXISTS "{APP_ROLE}"'))
    admin.dispose()


def _user(session, name: str) -> str:
    uid = str(uuid.uuid4())
    session.add(
        database.AppUserV1(
            id=uid,
            username=name,
            password_hash="$argon2id$dummy",
            role="trader",
            status="active",
            token_version=1,
            failed_login_count=0,
            password_changed_at=database.utc_now(),
        )
    )
    session.flush()
    return uid


def _credential(session, user_id: str, label: str) -> str:
    cid = str(uuid.uuid4())
    session.add(
        database.ExchangeCredentialV1(
            credential_id=cid,
            user_id=user_id,
            exchange="binance",
            environment="testnet",
            account_label=label,
            status="pending_validation",
            validation_status="unverified",
            version=1,
            key_version=1,
            secret_version=1,
            permissions_json={},
        )
    )
    session.flush()
    return cid


@pytest.fixture()
def data(pg):
    Session = sessionmaker(bind=pg)
    with Session() as session:
        with session.begin():
            # The app role needs app.user_id for WITH CHECK on inserts.
            session.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": "seed"})
            tag = uuid.uuid4().hex[:8]
            alice = _user(session, f"rls_alice_{tag}")
            bob = _user(session, f"rls_bob_{tag}")
            # Users are not RLS-protected; credentials are inserted per owner.
            session.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": alice})
            alice_cred = _credential(session, alice, "alice-main")
            session.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": bob})
            bob_cred = _credential(session, bob, "bob-main")
    return Session, alice, bob, alice_cred, bob_cred


def test_force_rls_is_enabled(pg):
    with pg.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE relname IN ('exchange_credential_v1', "
                "'exchange_credential_ciphertext_v1')"
            )
        ).all()
    assert len(rows) == 2
    for _name, enabled, forced in rows:
        assert enabled is True
        assert forced is True


def test_owner_sees_only_own_rows(data):
    Session, alice, bob, alice_cred, bob_cred = data
    with Session() as session:
        with session.begin():
            apply_user_scope(session, alice)
            ids = {
                row.credential_id
                for row in session.execute(
                    text("SELECT credential_id FROM exchange_credential_v1")
                )
            }
    assert ids == {alice_cred}

    with Session() as session:
        with session.begin():
            apply_user_scope(session, bob)
            ids = {
                row.credential_id
                for row in session.execute(
                    text("SELECT credential_id FROM exchange_credential_v1")
                )
            }
    assert ids == {bob_cred}


def test_missing_scope_is_fail_closed(data):
    Session, *_rest = data
    with Session() as session:
        with session.begin():
            count = session.execute(
                text("SELECT count(*) FROM exchange_credential_v1")
            ).scalar_one()
            cipher_count = session.execute(
                text("SELECT count(*) FROM exchange_credential_ciphertext_v1")
            ).scalar_one()
    assert count == 0
    assert cipher_count == 0


def test_cross_user_update_and_delete_affect_no_rows(data):
    Session, alice, bob, alice_cred, _bob_cred = data
    with Session() as session:
        with session.begin():
            apply_user_scope(session, bob)
            updated = session.execute(
                text(
                    "UPDATE exchange_credential_v1 SET account_label='hijacked' "
                    "WHERE credential_id=:cid"
                ),
                {"cid": alice_cred},
            ).rowcount
            deleted = session.execute(
                text("DELETE FROM exchange_credential_v1 WHERE credential_id=:cid"),
                {"cid": alice_cred},
            ).rowcount
    assert updated == 0
    assert deleted == 0
    with Session() as session:
        with session.begin():
            apply_user_scope(session, alice)
            label = session.execute(
                text(
                    "SELECT account_label FROM exchange_credential_v1 WHERE credential_id=:cid"
                ),
                {"cid": alice_cred},
            ).scalar_one()
    assert label == "alice-main"


def test_insert_for_other_user_is_rejected(data):
    Session, alice, bob, _alice_cred, _bob_cred = data
    with Session() as session:
        with session.begin():
            apply_user_scope(session, bob)
            with pytest.raises((IntegrityError, DBAPIError)):
                _credential(session, alice, "stolen")


def test_ciphertext_rows_are_owner_scoped(data):
    Session, alice, bob, alice_cred, _bob_cred = data
    with Session() as session:
        with session.begin():
            apply_user_scope(session, alice)
            session.add(
                database.ExchangeCredentialCiphertextV1(
                    credential_id=alice_cred,
                    user_id=alice,
                    exchange="binance",
                    environment="testnet",
                    secret_type="api_key",
                    version=1,
                    ciphertext=b"opaque",
                )
            )
    with Session() as session:
        with session.begin():
            apply_user_scope(session, bob)
            visible = session.execute(
                text("SELECT count(*) FROM exchange_credential_ciphertext_v1")
            ).scalar_one()
    assert visible == 0
    with Session() as session:
        with session.begin():
            apply_user_scope(session, alice)
            visible = session.execute(
                text("SELECT count(*) FROM exchange_credential_ciphertext_v1")
            ).scalar_one()
    assert visible == 1
