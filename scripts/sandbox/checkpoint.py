#!/usr/bin/env python3
"""Gera checkpoint auditável do estado de execução do ZIA-TRADER-v17.

Um checkpoint NÃO é um commit: ele registra o estado real da árvore de trabalho
para permitir retomada sem reconstrução. Uso:

    python scripts/sandbox/checkpoint.py --label "fase2-registry-postgres" \
        --summary "Testes de concorrência do registry validados" \
        --next-action "Implementar backup/rollback de artefatos"

Saídas:
    .engineering/checkpoints/CP-<timestamp>-<label>.md
    .engineering/state/EXECUTION_HISTORY.md (linha acrescentada)
"""
from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTECTED_FILES = (
    "ai/feature_pipeline.py",
    "core/regime_detector.py",
    "learning/model_registry.py",
    "pytest.ini",
)


def _run(*args: str) -> str:
    result = subprocess.run(args, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    return (result.stdout or result.stderr).strip()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def _latest_test_log() -> tuple[str, str]:
    logs = sorted((REPO_ROOT / ".engineering" / "logs").glob("pytest-*.log"))
    if not logs:
        return "n/a", "nenhum log de teste encontrado"
    latest = logs[-1]
    text = latest.read_text(errors="replace")
    match = re.findall(r"^=+ (.*(?:passed|failed|error|skipped).*) =+$", text, re.MULTILINE)
    summary = match[-1] if match else text.strip().splitlines()[-1] if text.strip() else "vazio"
    return latest.name, summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--summary", default="")
    parser.add_argument("--next-action", default="")
    parser.add_argument("--blocker", default="")
    args = parser.parse_args()

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    branch = _run("git", "rev-parse", "--abbrev-ref", "HEAD")
    head = _run("git", "rev-parse", "HEAD")
    upstream = _run("git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    status = _run("git", "status", "--porcelain")
    diffstat = _run("git", "diff", "--stat")
    log_name, test_summary = _latest_test_log()

    hashes = []
    for rel in PROTECTED_FILES:
        path = REPO_ROOT / rel
        hashes.append(f"| `{rel}` | `{_sha256(path) if path.exists() else 'AUSENTE'}` |")

    changed = [line for line in status.splitlines() if line.strip()]
    body = f"""# Checkpoint {stamp} — {args.label}

| Campo | Valor |
| --- | --- |
| Timestamp (UTC) | {now.isoformat()} |
| Branch | `{branch}` |
| HEAD | `{head}` |
| Upstream | `{upstream or 'n/d'}` |
| Árvore de trabalho | {len(changed)} arquivo(s) modificado(s)/novo(s) |
| Último log de teste | `{log_name}` |
| Resultado | {test_summary} |

## Resumo
{args.summary or '(não informado)'}

## Arquivos alterados
```
{status or 'árvore limpa'}
```

## Diff stat
```
{diffstat or 'sem diff'}
```

## Hashes de arquivos protegidos (sha256[:16])
| Arquivo | Hash |
| --- | --- |
{chr(10).join(hashes)}

## Bloqueio atual
{args.blocker or 'nenhum'}

## Próxima ação exata
{args.next_action or '(não informada)'}
"""

    out_dir = REPO_ROOT / ".engineering" / "checkpoints"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"CP-{stamp}-{args.label}.md"
    out_path.write_text(body)

    history = REPO_ROOT / ".engineering" / "state" / "EXECUTION_HISTORY.md"
    history.parent.mkdir(parents=True, exist_ok=True)
    if not history.exists():
        history.write_text("# Histórico de execução\n\n| Timestamp | Label | HEAD | Testes | Próxima ação |\n| --- | --- | --- | --- | --- |\n")
    with history.open("a") as handle:
        handle.write(f"| {now.isoformat()} | {args.label} | `{head[:8]}` | {test_summary} | {args.next_action or '-'} |\n")

    print(f"checkpoint={out_path.relative_to(REPO_ROOT)}")
    print(f"tests={test_summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
