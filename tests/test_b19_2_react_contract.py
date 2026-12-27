"""B19.2: painel React (PR #49) integrado aos contratos reais do backend."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "frontend" / "src"


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_every_frontend_api_path_exists_in_backend():
    result = subprocess.run([sys.executable, "scripts/ci/react_api_contract_check.py"],
                            cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert "CONTRACT_OK" in result.stdout


def test_exchange_service_uses_real_credential_vault_contract():
    service = _read("frontend/src/services/exchangeService.js")
    assert "/exchange-credentials" in service
    assert "/exchanges/" not in service and "kraken" not in service.lower() and "coinbase" not in service.lower()
    for field in ("account_label", "api_key", "api_secret", "environment"):
        assert field in service


def test_auth_uses_username_form_login_and_session_storage():
    auth = _read("frontend/src/context/AuthContext.jsx")
    assert "application/x-www-form-urlencoded" in auth
    assert "URLSearchParams" in auth and "username" in auth
    assert "/users/me" in auth
    assert "sessionStorage" in auth and "localStorage" not in auth
    assert not re.search(r"\^\[\^\\s@\]", auth), "validação de e-mail do PR original não se aplica"


def test_dashboard_websocket_handshake_matches_backend():
    backend = _read("api/routers/engines.py")
    dashboard = _read("frontend/src/pages/Dashboard.jsx")
    assert '"b14_ws_auth_v1"' in backend.replace("'", '"')
    assert "b14_ws_auth_v1" in dashboard
    assert "access_token" in dashboard
    # Servidor fecha conexões ociosas em 30 s: o painel precisa de keepalive < 30 s.
    match = re.search(r"setInterval\(\(\) => \{\s*if \(socket.readyState === WebSocket.OPEN\).*?\}, (\d+)\)", dashboard, re.S)
    assert match and int(match.group(1)) < 30000
    def _code(text: str) -> str:
        return "\n".join(line for line in text.splitlines() if not line.strip().startswith(("//", "/*", "*")))
    for rel in ("frontend/src/pages/Dashboard.jsx", "frontend/src/utils/apiConfig.js", "frontend/src/context/AuthContext.jsx"):
        code = _code(_read(rel))
        assert "?token=" not in code and "token=" not in code.replace("access_token:", ""), f"token na URL em {rel}"


def test_no_hardcoded_dashboard_metrics_or_fake_navigation():
    dashboard = _read("frontend/src/pages/Dashboard.jsx")
    assert "/system/status" in dashboard
    assert "Métrica" not in dashboard
    for fake in ("#products", "#sales", "#analytics", "#reports"):
        assert fake not in _read("frontend/src/components/Sidebar.jsx")
        assert fake not in _read("frontend/src/components/Header.jsx")


def test_lockfile_versioned_and_exact_versions():
    package = _read("frontend/package.json")
    lock = ROOT / "frontend" / "package-lock.json"
    assert lock.is_file(), "package-lock.json deve ser versionado"
    ignore = _read("frontend/.gitignore")
    assert not re.search(r"(?m)^\s*package-lock\.json\s*$", ignore), "lockfile não pode ser ignorado"
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", "frontend/package-lock.json"],
                             cwd=ROOT, capture_output=True, text=True)
    assert tracked.returncode == 0, "frontend/package-lock.json precisa estar no Git"
    for dep in ("react", "react-dom", "axios", "vite", "@vitejs/plugin-react"):
        assert re.search(rf'"{re.escape(dep)}": "[~^]', package) is None, f"{dep} deve ter versão exata"


def test_frontend_image_serves_react_build_at_app():
    dockerfile = _read("Dockerfile.frontend")
    assert dockerfile.count("FROM ") == 2
    assert "npm ci" in dockerfile and "/build/dist/ /usr/share/nginx/html/app/" in dockerfile
    conf = _read("deploy/frontend-nginx.conf")
    assert "location /app/" in conf and "/app/index.html" in conf
    vite = _read("frontend/vite.config.js")
    assert "base: '/app/'" in vite and "sourcemap: false" in vite


def test_ci_builds_and_contract_checks_frontend():
    ci = _read(".github/workflows/ci.yml")
    assert "frontend:" in ci
    assert "npm ci" in ci and "npm run build" in ci
    assert "scripts/ci/react_api_contract_check.py" in ci
    # gitleaks: checksum verificado com falha explícita e escopo limitado a commits novos.
    assert 'test -n "${expected}"' in ci
    assert "--log-opts" in ci
