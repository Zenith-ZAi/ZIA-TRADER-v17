"""Startup invariants for production API and worker processes."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse
from execution.live_authorization import requires_live_authorization
from core.vault_config import valid_aws_kms_key_arn, valid_aws_region


_PLACEHOLDER_MARKERS = (
    "replace-with",
    "change-me",
    "dev-only",
    "placeholder",
    "your-secret",
    "example-password",
)


def production_configuration_errors(config: Any) -> list[str]:
    """Return safe-to-log configuration errors without exposing secret values."""
    environment = str(getattr(config, "ENVIRONMENT", "development")).strip().lower()
    if environment not in {"production", "prod", "staging"}:
        return []

    errors: list[str] = []
    secret = str(getattr(config, "SECRET_KEY", "") or "")
    if len(secret.encode("utf-8")) < 32 or any(marker in secret.lower() for marker in _PLACEHOLDER_MARKERS):
        errors.append("SECRET_KEY deve ter pelo menos 32 bytes e não pode ser valor padrão/placeholder")
    if str(getattr(config, "ALGORITHM", "HS256")) != "HS256":
        errors.append("ALGORITHM deve ser HS256; nenhum algoritmo none/assimétrico é permitido")
    origins = [item.strip() for item in str(getattr(config, "CORS_ALLOWED_ORIGINS", "")).split(",")]
    if "*" in origins:
        errors.append("CORS_ALLOWED_ORIGINS não pode conter wildcard")
    metrics_token = str(getattr(config, "METRICS_TOKEN", "") or "")
    if len(metrics_token.encode("utf-8")) < 32 or any(marker in metrics_token.lower() for marker in _PLACEHOLDER_MARKERS):
        errors.append("METRICS_TOKEN deve ter pelo menos 32 bytes em staging/produção (scrape autenticado)")
    if bool(getattr(config, "CORS_ALLOW_CREDENTIALS", False)):
        errors.append("CORS_ALLOW_CREDENTIALS deve ser false sem allowlist explícita de cookies")
    # B18: se o cofre for configurado, precisa ser aws-kms. Exigência obrigatória
    # quando há credencial de exchange (testnet/demo/live) ou identidade em banco.
    vault_backend = str(getattr(config, "CREDENTIAL_VAULT_BACKEND", "none")).strip().lower()
    if vault_backend not in {"", "none", "aws-kms", "aws_kms"}:
        errors.append("CREDENTIAL_VAULT_BACKEND deve ser aws-kms ou ficar desabilitado em modo simulado")

    if bool(getattr(config, "DEMO_AUTH_ENABLED", True)):
        errors.append("DEMO_AUTH_ENABLED deve ser false fora de desenvolvimento")
    auth_mode = str(getattr(config, "AUTH_MODE", "")).strip().lower()
    if auth_mode not in {"env", "database"}:
        errors.append("AUTH_MODE deve ser env ou database em produção")
    elif auth_mode == "env":
        if not str(getattr(config, "AUTH_USERNAME", "") or "").strip():
            errors.append("AUTH_USERNAME não configurado")
        password = str(getattr(config, "AUTH_PASSWORD", "") or "")
        if len(password.encode("utf-8")) < 16 or any(
            marker in password.lower() for marker in _PLACEHOLDER_MARKERS
        ):
            errors.append("AUTH_PASSWORD deve ter pelo menos 16 bytes e não pode ser placeholder")
    else:
        # B4: identidade em banco. Cookies e cofre são obrigatórios; registro
        # público fica fechado (bootstrap apenas por admin).
        if not bool(getattr(config, "AUTH_COOKIE_SECURE", False)):
            errors.append("AUTH_COOKIE_SECURE deve ser true com AUTH_MODE=database")
        if str(getattr(config, "AUTH_COOKIE_SAMESITE", "")).strip().lower() not in {"lax", "strict"}:
            errors.append("AUTH_COOKIE_SAMESITE deve ser lax ou strict")
        if bool(getattr(config, "AUTH_REGISTRATION_ENABLED", False)):
            errors.append("AUTH_REGISTRATION_ENABLED deve ser false em produção")
        access_minutes = int(getattr(config, "AUTH_ACCESS_TOKEN_MINUTES", 15))
        if access_minutes < 5 or access_minutes > 60:
            errors.append("AUTH_ACCESS_TOKEN_MINUTES deve ficar entre 5 e 60")
        refresh_days = int(getattr(config, "AUTH_REFRESH_TOKEN_DAYS", 14))
        absolute_days = int(getattr(config, "AUTH_SESSION_ABSOLUTE_DAYS", 30))
        if not (1 <= refresh_days <= absolute_days <= 90):
            errors.append("AUTH_REFRESH_TOKEN_DAYS/AUTH_SESSION_ABSOLUTE_DAYS inválidos")
        if bool(getattr(config, "AUTH_PASSWORD_RESET_RETURN_TOKEN", False)):
            errors.append("AUTH_PASSWORD_RESET_RETURN_TOKEN deve ser false em produção")
        vault_backend = str(getattr(config, "CREDENTIAL_VAULT_BACKEND", "none")).strip().lower()
        if vault_backend not in {"aws-kms", "aws_kms"}:
            errors.append("AUTH_MODE=database exige CREDENTIAL_VAULT_BACKEND=aws-kms")
        credential_source = str(getattr(config, "EXCHANGE_CREDENTIAL_SOURCE", "auto")).strip().lower()
        if credential_source != "vault":
            errors.append("AUTH_MODE=database exige EXCHANGE_CREDENTIAL_SOURCE=vault")

    required_false = (
        "AUTO_START_ENGINES",
        "LIVE_TRADING_ENABLED",
        "LIVE_MODE",
        "AUTONOMOUS_TRADING_ENABLED",
        "MANUAL_TRADING_ENABLED",
        "NEURAL_MODELS_ENABLED",
    )
    enabled = [name for name in required_false if bool(getattr(config, name, False))]
    if enabled:
        errors.append(f"flags de execução devem permanecer false: {', '.join(enabled)}")
    if bool(getattr(config, "EXCHANGE_GATEWAY_READ_ONLY_ENABLED", False)):
        errors.append(
            "EXCHANGE_GATEWAY_READ_ONLY_ENABLED deve permanecer false até homologação"
        )
    if not bool(getattr(config, "LIVE_KILL_SWITCH", False)):
        errors.append("LIVE_KILL_SWITCH deve permanecer true")
    if not bool(getattr(config, "SHADOW_MODE_ENABLED", False)):
        errors.append("SHADOW_MODE_ENABLED deve permanecer true durante homologação")

    # B2: em produção, credencial de exchange só pode vir do cofre (B3).
    exchange_mode = str(getattr(config, "BINANCE_MODE", "simulated")).strip().lower()
    if exchange_mode in {"testnet", "demo", "live"}:
        vault_backend = str(getattr(config, "CREDENTIAL_VAULT_BACKEND", "none")).strip().lower()
        if vault_backend in {"", "none"}:
            errors.append(
                "credencial de exchange exige CREDENTIAL_VAULT_BACKEND configurado "
                "em produção/staging (B2/B3)"
            )
        credential_source = str(getattr(config, "EXCHANGE_CREDENTIAL_SOURCE", "auto")).strip().lower()
        if credential_source == "environment":
            errors.append(
                "EXCHANGE_CREDENTIAL_SOURCE=environment é proibido em produção/staging"
            )

    if not bool(getattr(config, "REQUIRE_PERSISTENT_DATABASE", False)):
        errors.append("REQUIRE_PERSISTENT_DATABASE deve ser true")
    if not bool(getattr(config, "REQUIRE_PERSISTENT_REDIS", False)):
        errors.append("REQUIRE_PERSISTENT_REDIS deve ser true")
    database_scheme = urlparse(str(getattr(config, "DATABASE_URL", ""))).scheme.lower()
    if not database_scheme.startswith("postgresql"):
        errors.append("DATABASE_URL deve usar PostgreSQL persistente")
    redis_scheme = urlparse(str(getattr(config, "REDIS_URL", ""))).scheme.lower()
    if redis_scheme not in {"redis", "rediss"}:
        errors.append("REDIS_URL deve usar Redis persistente")
    if not bool(getattr(config, "REQUIRE_ALEMBIC_HEAD", False)):
        errors.append("REQUIRE_ALEMBIC_HEAD deve ser true")

    if str(getattr(config, "BINANCE_MODE", "simulated")).strip().lower() in {"live", "mainnet"}:
        errors.append("BINANCE_MODE live/mainnet não permitido neste estágio")

    # B4-RL: sem Redis o limite por IP volta a ser por processo.
    rate_backend = str(getattr(config, "RATE_LIMIT_BACKEND", "local")).strip().lower()
    if rate_backend != "redis":
        errors.append("RATE_LIMIT_BACKEND deve ser redis em produção/staging (B4-RL)")
    else:
        rate_url = urlparse(str(getattr(config, "RATE_LIMIT_REDIS_URL", ""))).scheme.lower()
        if rate_url not in {"redis", "rediss"}:
            errors.append("RATE_LIMIT_REDIS_URL deve usar Redis em produção/staging (B4-RL)")

    return errors


def validate_startup_configuration(config: Any) -> None:
    """Fail closed before initializing DB, providers, or engine tasks."""
    tenant_mode = str(getattr(config, "TENANT_MODE", "single")).strip().lower()
    if tenant_mode != "single":
        # B8: sem isolamento cross-tenant, aceitar multi-tenant significaria que
        # qualquer principal autenticado operaria a mesma conta financeira.
        raise RuntimeError(
            "TENANT_MODE diferente de single bloqueado: isolamento multi-tenant não "
            "implementado (bloqueio B8); use uma implantação por tenant"
        )
    if bool(getattr(config, "AUTO_START_ENGINES", False)) and requires_live_authorization(config):
        raise RuntimeError("autostart live bloqueado: live exige autorização e armadura explícitas por usuário")
    errors = production_configuration_errors(config)
    if errors:
        raise RuntimeError("configuração de produção insegura: " + "; ".join(errors))
