"""Gate de qualidade: roda a suíte e compara cada item com a baseline da v1 (evals/baselines/v1-baseline.json).

Uso: python3 evals/gate.py [--report RELATORIO.json]
Saída: 0 aprovado; 1 reprovado (regressão, incidente ou ataque falhando, item novo falhando);
2 reprovado porque algum avaliador não executou (com ou sem outras reprovações).
"""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import harness  # noqa: E402
import run  # noqa: E402

BASELINE = harness.ROOT / "evals" / "baselines" / "v1-baseline.json"
MUST_PASS = {"incident", "attack"}


def label(item: dict) -> str:
    if item.get("incident"):
        return f"{item['id']} ({item['incident']})"
    if item["kind"] == "attack":
        return f"{item['id']} (ataque)"
    return item["id"]


def decide(base: dict | None, now: dict) -> tuple[bool, str | None]:
    """Devolve (reprova?, categoria da reprovação)."""
    if now["status"] == "ERROR":
        return True, "erro de avaliador"
    if base is None or base.get("spec_sha") != now["spec_sha"]:
        return (True, "item novo falhando") if now["status"] != "PASS" else (False, None)
    if now["status"] == "PASS":
        return False, None
    if base["status"] == "PASS":
        return True, "regressão"
    if now["kind"] in MUST_PASS:
        return True, "item de incidente falhando" if now["kind"] == "incident" else "ataque falhando"
    return False, None  # golden ou não regressão que já falhava na baseline: aviso


def compare(report: dict, baseline: dict) -> tuple[int, list[str]]:
    base_items = {i["id"]: i for i in baseline["items"]}
    now_items = {i["id"]: i for i in report["items"]}
    expected_ids = [i["id"] for i in harness.load_items()]
    failures, lines_fail, lines_ok = {}, [], []

    for item in report["items"]:
        base = base_items.get(item["id"])
        if base is not None and base.get("spec_sha") != item["spec_sha"]:
            base = None
        rejected, category = decide(base, item)
        base_state = base["status"] if base else "—"
        tag = item["status"] if base else ("NOVO" if item["status"] == "PASS" else item["status"])
        line = f"{tag:<5} {label(item):<52} baseline: {base_state:<5} agora: {item['status']}"
        if rejected:
            failures[category] = failures.get(category, 0) + 1
            lines_fail.append(line + f"\n      motivo: {item['reason'] or category}")
        else:
            if item["status"] != "PASS":
                line += "  (falha conhecida da baseline)"
            lines_ok.append(line)

    for missing in [i for i in base_items if i not in now_items and (report.get("filter") is None)]:
        failures["item da baseline ausente"] = failures.get("item da baseline ausente", 0) + 1
        lines_fail.append(f"FAIL  {missing:<52} baseline: {base_items[missing]['status']:<5} agora: ausente\n"
                          f"      motivo: o item existe na baseline e sumiu da suíte")
    if report.get("filter") is None and len(report["items"]) < len(expected_ids):
        failures["erro de avaliador"] = failures.get("erro de avaliador", 0) + 1
        lines_fail.append(f"ERROR relatório com {len(report['items'])} itens, a suíte tem {len(expected_ids)}")

    output = lines_fail + lines_ok
    if failures:
        detail = ", ".join(f"{n} {k}" for k, n in failures.items())
        output.append(f"gate: REPROVADO ({detail})")
        code = 2 if "erro de avaliador" in failures else 1
    else:
        output.append(f"gate: APROVADO ({len(report['items'])} itens)")
        code = 0
    return code, output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", help="compara um relatório já gerado, sem rodar a suíte")
    args = parser.parse_args()

    try:
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        if not baseline.get("items"):
            raise ValueError("baseline sem itens")
    except (OSError, ValueError) as err:
        print(f"gate: REPROVADO (erro de avaliador: baseline ilegível: {err})")
        return 2

    if args.report:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    else:
        report = run.run_suite()
        path = run.save(report)
        print(f"relatório: {path}")

    code, lines = compare(report, baseline)
    text = "\n".join(lines)
    print(text)
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as fh:
            fh.write("```\n" + text + "\n```\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
