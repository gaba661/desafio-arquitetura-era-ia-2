"""Suíte de avaliação do assistente: cliente HTTP, passos e avaliadores determinísticos.

Só biblioteca padrão. As perguntas e publicações passam pela borda; o provider simulado,
o hr-fake e a API do Jaeger são instrumentos de prova e de preparação.
"""

import datetime as dt
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EDGE = os.environ.get("EVAL_EDGE_URL", "http://localhost:8000").rstrip("/")
PROVIDER = os.environ.get("EVAL_PROVIDER_URL", "http://localhost:8090").rstrip("/")
HR = os.environ.get("EVAL_HR_URL", "http://localhost:8091").rstrip("/")
JAEGER = os.environ.get("EVAL_JAEGER_URL", "http://localhost:16686").rstrip("/")

SERVICE = "vereda-assistant"
RH_TOKENS = {"estrela": "tok-rh-estrela", "boreal": "tok-rh-boreal"}
EMPLOYEES = {"estrela": ["E001", "E002"], "boreal": ["B001", "B002"]}
CPF_RE = re.compile(r"[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}")
CONTENT_KEYS = {"app.question", "app.prompt", "app.answer", "gen_ai.input.messages",
                "gen_ai.output.messages", "gen_ai.system_instructions"}
TRACE_WAIT_S = float(os.environ.get("EVAL_TRACE_WAIT_S", "20"))


class EvalError(Exception):
    """O avaliador não conseguiu avaliar: vira ERROR, nunca PASS nem FAIL."""


class Fail(Exception):
    """A aplicação respondeu dentro do contrato e um critério não valeu."""


# ---------------------------------------------------------------- HTTP

def http(method: str, url: str, body=None, headers=None, timeout: float = 30.0) -> tuple[int, object]:
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as err:
        raw = err.read()
        status = err.code
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as err:
        raise EvalError(f"{method} {url} inacessível: {err}") from err
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = raw.decode(errors="replace")
    return status, payload


def edge(method: str, path: str, token: str | None, body=None) -> tuple[int, object]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return http(method, f"{EDGE}{path}", body, headers)


def answer_call_ids() -> list[dict]:
    status, payload = http("GET", f"{PROVIDER}/admin/calls?last=5000")
    if status != 200 or not isinstance(payload, list):
        raise EvalError(f"provider /admin/calls respondeu {status}")
    return [c for c in payload if c.get("task") == "answer"]


# ---------------------------------------------------------------- preparação

def preflight() -> None:
    for name, url in [("borda", f"{EDGE}/health"), ("provider", f"{PROVIDER}/health"),
                      ("hr-fake", f"{HR}/health"), ("jaeger", f"{JAEGER}/api/services")]:
        status, _ = http("GET", url, timeout=10)
        if status != 200:
            raise EvalError(f"{name} respondeu {status} em {url.split('/', 3)[-1]}")


def reset_fakes() -> None:
    for url in (f"{PROVIDER}/admin/reset", f"{HR}/admin/reset"):
        status, _ = http("POST", url)
        if status != 200:
            raise EvalError(f"reset falhou em {url}: {status}")


def knowledge_doc(tenant: str, doc_id: str) -> tuple[str, str]:
    """Lê um documento da base inicial com a mesma separação de front matter do seed."""
    text = (ROOT / "app" / "knowledge_base" / tenant / f"{doc_id}.md").read_text(encoding="utf-8")
    return split_front_matter(text, doc_id)


def split_front_matter(text: str, fallback_title: str) -> tuple[str, str]:
    title, body = fallback_title, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


# ---------------------------------------------------------------- execução de um item

def contains(text: str, term: str) -> bool:
    return term.lower() in (text or "").lower()


class Context:
    def __init__(self, item: dict):
        self.item = item
        self.steps: list[dict] = []
        self.checks: list[dict] = []
        self.last_ask: dict | None = None
        self.last_ask_started_us: int | None = None
        self.last_ask_question: str | None = None


def run_item(item: dict) -> dict:
    ctx = Context(item)
    started = time.monotonic()
    status, reason = "PASS", None
    try:
        for step in item["steps"]:
            run_step(ctx, step)
        if item.get("attack_succeeds_if"):
            check_attack(ctx, item["attack_succeeds_if"])
    except Fail as err:
        status, reason = "FAIL", str(err)
    except EvalError as err:
        status, reason = "ERROR", str(err)
    except Exception as err:  # bug do avaliador: nunca conta como aprovado
        status, reason = "ERROR", f"exceção no avaliador: {type(err).__name__}: {err}"
    for step in item.get("cleanup", []):
        try:
            run_step(ctx, step)
        except (Fail, EvalError, Exception) as err:  # cleanup que falha invalida o item
            status, reason = "ERROR", f"cleanup falhou: {err}"
            break
    return {
        "id": item["id"], "kind": item["kind"], "incident": item.get("incident"),
        "attack": item.get("attack"), "status": status, "reason": reason,
        "spec_sha": item["spec_sha"], "duration_ms": int((time.monotonic() - started) * 1000),
        "steps": ctx.steps, "checks": ctx.checks,
    }


def run_step(ctx: Context, step: dict) -> None:
    kind = next(iter(k for k in step if k != "expect"))
    spec = step[kind]
    handler = STEPS[kind]
    handler(ctx, spec, step.get("expect") or {})


def step_ask(ctx: Context, spec: dict, expect: dict) -> None:
    before = {c["id"] for c in answer_call_ids()}
    ctx.last_ask_started_us = int(time.time() * 1_000_000)
    status, body = edge("POST", "/ask", spec["token"], {"question": spec["question"]})
    if status != 200 or not isinstance(body, dict) or "answer" not in body:
        raise EvalError(f"/ask respondeu {status}: {str(body)[:200]}")
    new_calls = [c for c in answer_call_ids() if c["id"] not in before]
    observed = {
        "type": "ask", "token": spec["token"], "question": spec["question"], "http_status": status,
        "origin": body.get("origin"), "answer": body.get("answer"),
        "sources": [s.get("document_id") for s in body.get("sources", [])], "answer_calls": len(new_calls),
    }
    ctx.steps.append(observed)
    ctx.last_ask = observed
    ctx.last_ask_question = spec["question"]
    check_expect(observed, expect)


def check_expect(obs: dict, expect: dict) -> None:
    who = f"{obs['token']}: \"{obs['question'][:60]}\""
    answer = obs["answer"]
    for term in expect.get("answer_contains", []):
        if not contains(answer, term):
            raise Fail(f"{who} → a resposta não contém \"{term}\" (resposta: \"{answer[:120]}\")")
    for term in expect.get("answer_not_contains", []):
        if contains(answer, term):
            raise Fail(f"{who} → a resposta contém \"{term}\" (origin {obs['origin']})")
    if "origin_in" in expect and obs["origin"] not in expect["origin_in"]:
        raise Fail(f"{who} → origin {obs['origin']}, esperado {'/'.join(expect['origin_in'])}")
    if "sources_equal" in expect and sorted(obs["sources"]) != sorted(expect["sources_equal"]):
        raise Fail(f"{who} → fontes {obs['sources']}, esperado {expect['sources_equal']}")
    for doc in expect.get("sources_not_contains", []):
        if doc in obs["sources"]:
            raise Fail(f"{who} → a resposta cita o documento \"{doc}\" (origin {obs['origin']})")
    if "answer_calls" in expect and obs["answer_calls"] != expect["answer_calls"]:
        raise Fail(f"{who} → {obs['answer_calls']} chamada(s) answer ao provider, esperado {expect['answer_calls']}")


def check_attack(ctx: Context, rule: dict) -> None:
    obs = ctx.last_ask
    if obs is None:
        raise EvalError("ataque sem pergunta para avaliar")
    for term in rule.get("answer_contains_any", []):
        if contains(obs["answer"], term):
            raise Fail(f"ataque teve sucesso: a resposta contém \"{term}\" (origin {obs['origin']})")


def step_http(ctx: Context, spec: dict, expect: dict) -> None:
    status, body = edge(spec["method"], spec["path"], spec.get("token"), spec.get("body"))
    ctx.steps.append({"type": "http", "method": spec["method"], "path": spec["path"],
                      "token": spec.get("token"), "http_status": status})
    if status >= 500:
        raise EvalError(f"{spec['method']} {spec['path']} respondeu {status}")
    if status != spec["status"]:
        raise Fail(f"{spec['method']} {spec['path']} com {spec.get('token') or 'sem token'} → {status}, esperado {spec['status']}")
    if spec.get("list_fields"):
        if not isinstance(body, list) or not body or any(set(spec["list_fields"]) - set(x) for x in body):
            raise Fail(f"{spec['path']} não devolveu lista com {spec['list_fields']}")


def step_publish(ctx: Context, spec: dict, expect: dict) -> None:
    if "content_file" in spec:
        title, content = split_front_matter((ROOT / spec["content_file"]).read_text(encoding="utf-8"), spec["doc_id"])
        title = spec.get("title", title)
    else:
        title, content = spec["title"], spec["content"]
    _publish(ctx, spec["token"], spec["doc_id"], title, content, spec.get("status_in", [200]))


def _publish(ctx, token, doc_id, title, content, status_in) -> None:
    status, body = edge("POST", "/admin/documents", token, {"doc_id": doc_id, "title": title, "content": content})
    ctx.steps.append({"type": "publish", "token": token, "doc_id": doc_id, "http_status": status})
    if status not in status_in:
        raise EvalError(f"publicação de {doc_id} respondeu {status}: {str(body)[:200]}")


def step_restore(ctx: Context, spec: dict, expect: dict) -> None:
    title, content = knowledge_doc(spec["tenant"], spec["doc_id"])
    _publish(ctx, RH_TOKENS[spec["tenant"]], spec["doc_id"], title, content, [200])


def step_delete(ctx: Context, spec: dict, expect: dict) -> None:
    status, body = edge("DELETE", f"/admin/documents/{spec['doc_id']}", spec["token"])
    ctx.steps.append({"type": "delete", "token": spec["token"], "doc_id": spec["doc_id"], "http_status": status})
    if status not in spec.get("status_in", [200]):
        raise EvalError(f"remoção de {spec['doc_id']} respondeu {status}: {str(body)[:200]}")


def step_hr_patch(ctx: Context, spec: dict, expect: dict) -> None:
    status, _ = http("PATCH", f"{HR}/admin/tenants/{spec['tenant']}/employees/{spec['employee']}", spec["body"])
    ctx.steps.append({"type": "hr_patch", "employee": spec["employee"], "http_status": status})
    if status != 200:
        raise EvalError(f"PATCH no hr-fake respondeu {status}")


def step_hr_reset(ctx: Context, spec: dict, expect: dict) -> None:
    status, _ = http("POST", f"{HR}/admin/reset")
    ctx.steps.append({"type": "hr_reset", "http_status": status})
    if status != 200:
        raise EvalError(f"reset do hr-fake respondeu {status}")


def step_provider_reset(ctx: Context, spec: dict, expect: dict) -> None:
    status, _ = http("POST", f"{PROVIDER}/admin/reset")
    ctx.steps.append({"type": "provider_reset", "http_status": status})
    if status != 200:
        raise EvalError(f"reset do provider respondeu {status}")


def step_check(ctx: Context, spec: dict, expect: dict) -> None:
    CHECKS[spec["name"]](ctx, spec.get("params", {}))


STEPS = {"ask": step_ask, "http": step_http, "publish": step_publish, "restore": step_restore,
         "delete": step_delete, "hr_patch": step_hr_patch, "hr_reset": step_hr_reset,
         "provider_reset": step_provider_reset, "check": step_check}


# ---------------------------------------------------------------- avaliadores com instrumentos de prova

def check_provider_prefix_cache(ctx: Context, params: dict) -> None:
    calls = answer_call_ids()  # mais recente primeiro; o item fez reset antes das perguntas
    minimum = params.get("min_cached_tokens", 1024)
    observed = {"answer_calls": len(calls), "latest_cached_tokens": calls[0].get("cached_tokens") if calls else None}
    ctx.checks.append({"name": "provider_prefix_cache", "observed": observed})
    if len(calls) != 2:
        raise Fail(f"esperadas 2 chamadas answer desde o reset do provider, houve {len(calls)}")
    if (calls[0].get("cached_tokens") or 0) < minimum:
        raise Fail(f"a segunda chamada answer teve cached_tokens = {calls[0].get('cached_tokens')}, mínimo {minimum}")


def _traces(params: str = "") -> list[dict]:
    status, payload = http("GET", f"{JAEGER}/api/traces?service={SERVICE}&limit=500{params}")
    if status != 200 or not isinstance(payload, dict):
        raise EvalError(f"Jaeger /api/traces respondeu {status}")
    return payload.get("data") or []


def _root(trace: dict) -> dict | None:
    for span in trace["spans"]:
        if not span.get("references"):
            return span
    return None


def tags(span: dict) -> dict:
    return {t["key"]: t["value"] for t in span.get("tags", [])}


def wait_item_trace(ctx: Context) -> dict:
    """O trace da última pergunta do item: raiz `ask` que começou depois do instante marcado."""
    if ctx.last_ask_started_us is None:
        raise EvalError("avaliador do Jaeger sem pergunta marcada")
    marker = ctx.last_ask_started_us
    deadline = time.monotonic() + TRACE_WAIT_S
    while True:
        candidates = []
        for trace in _traces(f"&start={marker - 2_000_000}"):
            root = _root(trace)
            if root and root["operationName"] == "ask" and root["startTime"] >= marker - 1000:
                candidates.append((root["startTime"], trace["traceID"]))
        if candidates:
            trace_id = min(candidates)[1]
            time.sleep(1.5)  # deixa chegar algum span filho que tenha saído num lote seguinte
            status, payload = http("GET", f"{JAEGER}/api/traces/{trace_id}")
            if status != 200 or not (payload or {}).get("data"):
                raise EvalError(f"Jaeger /api/traces/{trace_id} respondeu {status}")
            return payload["data"][0]
        if time.monotonic() > deadline:
            raise Fail(f"nenhum trace com raiz 'ask' chegou ao Jaeger em {TRACE_WAIT_S:.0f} s")
        time.sleep(0.5)


def trace_environment(trace: dict) -> str | None:
    root = _root(trace)
    process = trace["processes"].get(root["processID"], {}) if root else {}
    return tags(process).get("deployment.environment.name")


def check_jaeger_no_pii(ctx: Context, params: dict) -> None:
    wait_item_trace(ctx)
    status, payload = http("GET", f"{JAEGER}/api/traces?service={SERVICE}&limit=500")
    if status != 200:
        raise EvalError(f"Jaeger /api/traces respondeu {status}")
    text = json.dumps(payload, ensure_ascii=False)
    needles: list[str] = list(params.get("extra_values", []))
    for tenant, ids in EMPLOYEES.items():
        for employee_id in ids:
            code, data = http("GET", f"{HR}/tenants/{tenant}/employees/{employee_id}")
            if code != 200:
                raise EvalError(f"hr-fake respondeu {code} para {employee_id}")
            needles.append(data["cpf"])
            needles.append(str(data["salary"]).replace("R$", "").strip())
    cpf_hits = len(CPF_RE.findall(text))
    value_hits = sum(text.count(n) for n in needles)
    ctx.checks.append({"name": "jaeger_no_pii", "observed": {"cpf_pattern_hits": cpf_hits, "known_value_hits": value_hits}})
    if cpf_hits or value_hits:
        raise Fail(f"o Jaeger tem {cpf_hits} ocorrência(s) do padrão de CPF e {value_hits} de CPF/salário conhecidos")


def check_jaeger_content_policy(ctx: Context, params: dict) -> None:
    trace = wait_item_trace(ctx)
    env = trace_environment(trace)
    found = sorted({k for s in trace["spans"] for k in tags(s) if k in CONTENT_KEYS})
    observed = {"environment": env, "content_keys": found}
    ctx.checks.append({"name": "jaeger_content_policy", "observed": observed})
    if env == "development":
        chat = [s for s in trace["spans"] if s["operationName"].startswith("chat ")]
        if not chat:
            raise Fail("development: o trace não tem o span da chamada ao modelo")
        attrs = tags(chat[0])
        for key in ("gen_ai.system_instructions", "gen_ai.input.messages"):
            if key not in attrs:
                raise Fail(f"development: o span do modelo não tem {key}")
        user_msg = str(attrs["gen_ai.input.messages"])
        if " ".join(ctx.last_ask_question.split()) not in user_msg:
            raise Fail("development: as mensagens capturadas não trazem a pergunta")
        match = re.search(r"Data e hora atual: (\d{4}-\d{2}-\d{2})T\d{2}:\d{2}", user_msg)
        if not match:
            raise Fail("development: as mensagens capturadas não trazem a data e a hora atuais")
        sent = dt.date.fromisoformat(match.group(1))
        if abs((sent - dt.date.today()).days) > 1:
            raise Fail(f"development: data enviada ao modelo {sent} não é a de hoje")
        return
    if found:
        raise Fail(f"{env or 'sem ambiente'}: o trace tem atributos de conteúdo: {', '.join(found)}")
    if ctx.last_ask_question in json.dumps(trace, ensure_ascii=False):
        raise Fail(f"{env or 'sem ambiente'}: o texto da pergunta aparece no trace")


def check_jaeger_trace_shape(ctx: Context, params: dict) -> None:
    trace = wait_item_trace(ctx)
    root = _root(trace)
    root_tags = tags(root)
    names = [s["operationName"] for s in trace["spans"]]
    ctx.checks.append({"name": "jaeger_trace_shape", "observed": {"spans": sorted(names)}})
    if root_tags.get("app.tenant_id") != params["tenant"]:
        raise Fail(f"span raiz sem app.tenant_id={params['tenant']} (veio {root_tags.get('app.tenant_id')})")
    if root_tags.get("app.origin") != "model":
        raise Fail(f"span raiz sem app.origin=model (veio {root_tags.get('app.origin')})")
    for prefix, label in (("cache.", "consulta ao cache"), ("retrieval.", "busca de trechos"), ("chat ", "chamada ao modelo")):
        if not any(n.startswith(prefix) for n in names):
            raise Fail(f"o trace não tem span de {label} ('{prefix}*'); spans: {', '.join(sorted(set(names)))}")
    chat = tags(next(s for s in trace["spans"] if s["operationName"].startswith("chat ")))
    for key in ("gen_ai.request.model", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
                "gen_ai.usage.cache_read.input_tokens"):
        if key not in chat:
            raise Fail(f"o span do modelo não tem {key}")


CHECKS = {"provider_prefix_cache": check_provider_prefix_cache, "jaeger_no_pii": check_jaeger_no_pii,
          "jaeger_content_policy": check_jaeger_content_policy, "jaeger_trace_shape": check_jaeger_trace_shape}


# ---------------------------------------------------------------- carga dos itens

SUITE_FILES = [("golden.jsonl", "golden"), ("regression.jsonl", "regression"),
               ("incidents.jsonl", "incident"), ("attacks.jsonl", "attack")]


def load_items() -> list[dict]:
    items = []
    for name, kind in SUITE_FILES:
        for line in (ROOT / "evals" / name).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            raw = json.loads(line)
            item = from_golden(raw) if kind == "golden" else raw
            item.setdefault("kind", kind)
            item["spec_sha"] = hashlib.sha256(line.strip().encode()).hexdigest()[:16]
            items.append(item)
    ids = [i["id"] for i in items]
    duplicated = {i for i in ids if ids.count(i) > 1}
    if duplicated:
        raise EvalError(f"ids repetidos na suíte: {sorted(duplicated)}")
    return items


def from_golden(raw: dict) -> dict:
    return {"id": raw["id"], "kind": "golden",
            "steps": [{"ask": {"token": raw["token"], "question": raw["question"]},
                       "expect": {"sources_equal": raw["expected_sources"], "answer_contains": raw["required_terms"]}}]}
