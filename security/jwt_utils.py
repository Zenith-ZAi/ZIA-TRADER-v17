"""JWT helpers (HS256) with issuer/audience and explicit token types.

B4 adiciona `typ` (`access`/`mfa`) e `sid` (sessão server-side). A validação de
sessão, versão de token e status do usuário continua no `AuthService`; este
módulo apenas assina/decodifica sem nunca incluir segredos.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import jwt
from jwt.exceptions import InvalidTokenError as JWTError
from config.settings import settings

SECRET_KEY = settings.SECRET_KEY
ALGORITHM = settings.ALGORITHM
ACCESS_TOKEN_EXPIRE_MINUTES = settings.ACCESS_TOKEN_EXPIRE_MINUTES
_SUPPORTED_ALGORITHM = "HS256"


def _validated_algorithm(algorithm: Optional[str]) -> str:
    selected = algorithm or ALGORITHM
    if selected != _SUPPORTED_ALGORITHM:
        raise ValueError("somente HS256 é permitido para JWT")
    return selected


def create_access_token(
    data: dict,
    expires_delta: Optional[timedelta] = None,
    *,
    secret_key: Optional[str] = None,
    algorithm: Optional[str] = None,
    issuer: Optional[str] = None,
    audience: Optional[str] = None,
) -> str:
    """Gera um JWT com expiração e campos de segurança padrão."""
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    if "mfa_verified" not in to_encode:
        to_encode["mfa_verified"] = False
    to_encode.setdefault("typ", "access")
    to_encode.update({"exp": expire, "iat": now})
    if issuer:
        to_encode["iss"] = str(issuer)
    if audience:
        to_encode["aud"] = str(audience)
    return jwt.encode(
        to_encode,
        secret_key or SECRET_KEY,
        algorithm=_validated_algorithm(algorithm),
    )


def decode_token(
    token: str,
    *,
    secret_key: Optional[str] = None,
    algorithm: Optional[str] = None,
    issuer: Optional[str] = None,
    audience: Optional[str] = None,
) -> Dict[str, Any]:
    """Decodifica e valida assinatura/expiração; levanta `JWTError`."""
    payload = jwt.decode(
        token,
        secret_key or SECRET_KEY,
        algorithms=[_validated_algorithm(algorithm)],
        issuer=issuer,
        audience=audience,
        options={"require": ["exp", "iat"], "verify_signature": True, "verify_exp": True},
    )
    if not isinstance(payload.get("exp"), int) or not isinstance(payload.get("iat"), int):
        raise JWTError("exp/iat devem ser inteiros")
    if int(payload["iat"]) > int(datetime.now(timezone.utc).timestamp()) + 60:
        raise JWTError("iat no futuro")
    return payload


def verify_token(
    token: str,
    credentials_exception,
    *,
    secret_key: Optional[str] = None,
    algorithm: Optional[str] = None,
    issuer: Optional[str] = None,
    audience: Optional[str] = None,
) -> Dict[str, Any]:
    """Compatibilidade com o caminho legado; valida `sub` e devolve payload."""
    try:
        payload = decode_token(
            token,
            secret_key=secret_key,
            algorithm=algorithm,
            issuer=issuer,
            audience=audience,
        )
        if payload.get("sub") is None:
            raise credentials_exception
        return payload
    except JWTError:
        raise credentials_exception


def is_mfa_verified(payload: Dict[str, Any]) -> bool:
    """Verifica se o token passou pelo desafio MFA."""
    return bool(payload.get("mfa_verified", False))
