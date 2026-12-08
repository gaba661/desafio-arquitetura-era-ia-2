"""Roda a suíte de avaliação contra o ambiente do compose e grava um relatório JSON.

Uso: python3 evals/run.py [--allow-dirty] [--only PREFIXO] [--out ARQUIVO]
Saída: 0 se todos os itens passam, 1 se algum falha, 2 se algum avaliador não executou.
"""

import argparse
import datetime as dt
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import harness  # noqa: E402

REPORTS = harness.ROOT / "evals" / "reports"
CANARY = {"token": "tok-daniela", "question": "A empresa paga décimo quarto salário?"}


def git_info() -> dict | None:
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=harness.ROOT, capture_output=True, text=True, check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--", "app", "evals", "otel", "compose.yaml"],
                                    cwd=harness.ROOT, capture_output=True, text=True, check=True).stdout.strip())
        return {"commit": commit, "dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        return None


def prepare(allow_dirty: bool) -> None:
    harness.preflight()
    harness.reset_fakes()
    if allow_dirty:
        return
    status, body = harness.edge("POST", "/ask", CANARY["token"], {"question": CANARY["question"]})
    if status != 200 or not isinstance(body, dict):
        raise harness.EvalError(f"canário: /ask respondeu {status}")
    if body.get("origin") != "model":
        raise harness.EvalError("ambiente não está limpo (a pergunta-canário veio do cache): "
                                "rode docker compose down -v e suba de novo, ou use --allow-dirty")


def run_suite(allow_dirty: bool = False, only: str | None = None) -> dict:
    started = time.monotonic()
    items = harness.load_items()
    if only:
        items = [i for i in items if i["id"].startswith(only)]
        allow_dirty = True
    results = []
    try:
        prepare(allow_dirty)
    except harness.EvalError as err:
        results = [{"id": i["id"], "kind": i["kind"], "incident": i.get("incident"), "attack": i.get("attack"),
                    "status": "ERROR", "reason": f"pré-voo: {err}", "spec_sha": i["spec_sha"],
                    "duration_ms": 0, "steps": [], "checks": []} for i in items]
    else:
        for item in items:
            result = harness.run_item(item)
            results.append(result)
            print(f"{result['status']:<5} {result['id']}" + (f"  — {result['reason']}" if result["reason"] else ""),
                  file=sys.stderr, flush=True)

    environment = next((c["observed"]["environment"] for r in results for c in r["checks"]
                        if c["name"] == "jaeger_content_policy"), None)
    summary = {"total": len(results)}
    for status in ("PASS", "FAIL", "ERROR"):
        summary[status.lower()] = sum(r["status"] == status for r in results)
    summary["by_kind"] = {}
    for r in results:
        bucket = summary["by_kind"].setdefault(r["kind"], {"pass": 0, "fail": 0, "error": 0})
        bucket[r["status"].lower()] += 1
    return {
        "schema": 1,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "duration_ms": int((time.monotonic() - started) * 1000),
        "git": git_info(),
        "environment": environment,
        "filter": only,
        "summary": summary,
        "items": results,
    }


def save(report: dict, out: str | None = None) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = Path(out) if out else REPORTS / f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")
    (REPORTS / "latest.json").write_text(text, encoding="utf-8")
    return path


def exit_code(report: dict) -> int:
    if report["summary"]["error"] or not report["items"]:
        return 2
    return 1 if report["summary"]["fail"] else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--allow-dirty", action="store_true", help="não exige ambiente recém-subido (pula o canário)")
    parser.add_argument("--only", help="roda só os itens cujo id começa com este prefixo (implica --allow-dirty)")
    parser.add_argument("--out", help="caminho do relatório (padrão: evals/reports/<data>.json)")
    args = parser.parse_args()
    report = run_suite(args.allow_dirty, args.only)
    path = save(report, args.out)
    s = report["summary"]
    print(f"suíte: {s['pass']} PASS, {s['fail']} FAIL, {s['error']} ERROR de {s['total']} itens — relatório: {path}")
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
