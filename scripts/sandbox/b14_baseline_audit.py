#!/usr/bin/env python3
"""Auditoria determinística B14 somente leitura; não carrega artefatos executáveis."""
from __future__ import annotations
import hashlib
import json
import platform
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/evidence/b14"
for name in ("model_preflight", "market_replay", "virtual_execution", "gate_integration", "frontend_backend", "regression"):
    (EVIDENCE / name).mkdir(parents=True, exist_ok=True)

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def source_files():
    result = []
    for path in sorted(ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if any(x in rel.split("/") for x in (".venv", ".git", "backup_20261210T011714567377Z", "__pycache__")):
            continue
        result.append({"path": rel, "sha256": digest(path), "bytes": path.stat().st_size})
    return result

def endpoints():
    rows = []
    pattern = re.compile(r"@router\.(get|post|put|patch|delete|websocket)\(([^)]*)\)")
    for path in sorted((ROOT / "api/routers").glob("*.py")):
        for i, line in enumerate(path.read_text().splitlines(), 1):
            m = pattern.search(line)
            if m:
                rows.append({"source": str(path.relative_to(ROOT)), "line": i, "method": m.group(1), "path": m.group(2).strip().strip('"\',')})
    return rows

def main():
    version = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    files = source_files()
    datasets = []
    for p in sorted((ROOT / "data/raw/binance/spot").glob("*.csv.gz")):
        datasets.append({"path": p.relative_to(ROOT).as_posix(), "sha256": digest(p), "bytes": p.stat().st_size})
    manifest = ROOT / "data/manifests/binance_spot_1h_2022-01_2025-11.json"
    models = []
    allowed = {"model_name", "model_version", "artifact_sha256", "dataset_sha256", "input_dim", "sequence_length", "feature_columns", "feature_schema_version", "inference_contract_version", "output_contract", "classes", "production_eligible", "registry_status", "decision", "promotion_scope", "training_config"}
    for p in sorted((ROOT / "models").glob("*metadata.json")):
        d = json.loads(p.read_text())
        models.append({"path": p.relative_to(ROOT).as_posix(), "fields": {k: v for k, v in d.items() if k in allowed}})
    web = (ROOT / "web/app.js").read_text()
    contracts = []
    for i, line in enumerate(web.splitlines(), 1):
        for m in re.finditer(r'api\("([^"`]+)', line):
            contracts.append({"frontend_source": "web/app.js", "line": i, "route": m.group(1), "backend_authority_required": True})
        for m in re.finditer(r'api\(`([^`$]+)', line):
            contracts.append({"frontend_source": "web/app.js", "line": i, "route": m.group(1), "backend_authority_required": True})
    gates = []
    text = (ROOT / "execution/trading_gates.py").read_text()
    for gate, name in re.findall(r'"(G\d+)": "([a-z_]+)"', text):
        gates.append({"id": gate, "name": name, "source": "execution/trading_gates.py", "output_contract": "GateResult(gate_id, passed, status, reason, details)", "failure_behavior": "fail_closed / effective_action=hold", "integration_evidence": "PENDING_B14_MATRIX"})
    report = {
        "schema_version": "b14_baseline_audit_v1",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "code_version": {"head": version, "working_tree_dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip())},
        "execution_mode": "inspection_only", "production_eligible": False,
        "python": platform.python_version(), "source_file_count": len(files), "source_files": files,
        "datasets": datasets, "manifest": {"path": manifest.relative_to(ROOT).as_posix(), "sha256": digest(manifest)},
        "models": models, "api_endpoints": endpoints(), "frontend_routes": contracts, "gate_definitions": gates,
        "backend_modules": ["execution/simulated_execution.py", "execution/position_manager.py", "execution/execution_engine.py", "execution/oco_manager.py", "execution/trading_gates.py", "core/engine.py", "core/replay.py", "api/application.py", "api/dependencies.py"],
        "b13_evidence": {"focused_execution_tests": 13, "focused_log": "docs/evidence/b13_execution_focused.log", "final_report_present": (ROOT / "docs/ENGINEERING_B13_IMPLEMENTATION_REPORT.md").exists()},
        "initial_findings": [
            "Preservar broker, ledger e lifecycle B13 já validados.",
            "Modelos neurais atuais são regressões sintéticas; Ensemble ativo é sintético, B12 é candidato research-only.",
            "Frontend atual usa polling e não implementa conexão/reconexão WebSocket.",
            "Exibição de status de modelos/gates/broker/ledger e execução virtual está incompleta.",
            "Relatório final B13 ausente; logs focados preservados e resumo reportado usado como baseline da B14.",
            "Preflight calibrado exige hashes e schema correlacionados, sem promoção."
        ],
        "limitations": ["Auditoria funcional incremental; não load/soak/browser E2E.", "Sem credenciais reais nesta auditoria."],
    }
    destination = EVIDENCE / "baseline_audit.json"
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"report": str(destination), "files": len(files), "endpoints": len(report["api_endpoints"]), "gates": len(gates)}, indent=2))

if __name__ == "__main__":
    main()
