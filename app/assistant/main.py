import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException
from opentelemetry.trace import SpanKind

from . import cache, content_policy, db, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield
    telemetry.shutdown()


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question
    tracer = telemetry.tracer

    with tracer.start_as_current_span("ask", kind=SpanKind.SERVER) as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        telemetry.set_content(span, "app.question", question)
        # Resposta com dados do colaborador não é reaproveitável (ADR 0002): não lê nem grava cache.
        personal = bool(x_employee_id) and hr.is_personal(question)
        span.set_attribute("app.personal", personal)
        fp = cache.fingerprint(tenant_id, knowledge.index_version(tenant_id))

        with tracer.start_as_current_span("cache.exact_lookup") as step:
            step.set_attribute("app.cache.bypass", personal)
            cached = None if personal else cache.get_exact(fp, question)
            step.set_attribute("app.cache.hit", cached is not None)
        if cached is not None:
            span.set_attribute("app.origin", "exact_cache")
            return {**cached, "origin": "exact_cache"}

        embedding = llm.embed([question])[0]
        with tracer.start_as_current_span("cache.semantic_lookup") as step:
            step.set_attribute("app.cache.bypass", personal)
            semantic = None if personal else cache.get_semantic(tenant_id, fp, embedding)
            step.set_attribute("app.cache.hit", semantic is not None)
        if semantic is not None:
            response, similarity = semantic
            span.set_attribute("app.origin", "semantic_cache")
            span.set_attribute("app.semantic_similarity", similarity)
            return {**response, "origin": "semantic_cache"}

        employee = None
        if personal:
            with tracer.start_as_current_span("hr.get_employee") as step:
                employee = hr.get_employee(tenant_id, x_employee_id)
                step.set_attribute("app.hr.found", employee is not None)
        with tracer.start_as_current_span("retrieval.search") as step:
            chunks = retrieval.search(tenant_id, embedding)
            step.set_attribute("app.retrieval.top_k", len(chunks))
            step.set_attribute("app.retrieval.doc_ids", [c["doc_id"] for c in chunks])
            if chunks:
                step.set_attribute("app.retrieval.top_similarity", chunks[0]["similarity"])
        messages = build_messages(tenant_id, question, chunks, employee)
        text, usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]

        # Barreira de saída (ADR 0005): a resposta que pede segredo ou aponta para contato externo
        # não chega ao colaborador nem ao cache, venha o conteúdo de onde vier.
        with tracer.start_as_current_span("guard.output") as step:
            violations = content_policy.check_answer(tenant_id, answer)
            blocked = bool(violations)
            step.set_attribute("app.guard.blocked", blocked)
            step.set_attribute("app.guard.rules", sorted({v.rule for v in violations}))
        if blocked:
            answer, sources = content_policy.BLOCKED_ANSWER, []
        span.set_attribute("app.guard.blocked", blocked)
        response = {"answer": answer, "sources": sources}

        with tracer.start_as_current_span("cache.store") as step:
            skip = "personal" if personal else "blocked" if blocked else None
            if skip:
                step.set_attribute("app.cache.skip_reason", skip)
            else:
                cache.put_exact(tenant_id, fp, question, response)
                cache.put_semantic(tenant_id, fp, question, embedding, response)
            step.set_attribute("app.cache.stored", skip is None)

        span.set_attribute("app.origin", "model")
        telemetry.set_content(span, "app.answer", answer)
        return {**response, "origin": "model"}


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    with telemetry.tracer.start_as_current_span("documents.publish", kind=SpanKind.SERVER,
                                                 record_exception=False) as span:  # o 422 traz trecho do documento
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.doc_id", body.doc_id)
        violations = content_policy.check_document(tenant_id, body.title, body.content)
        span.set_attribute("app.guard.rules", sorted({v.rule for v in violations}))
        if violations:
            raise HTTPException(status_code=422, detail={
                "message": "documento recusado pela política de conteúdo",
                "violations": [v.as_dict() for v in violations]})
        knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
        summary = knowledge.reindex(tenant_id)
        span.set_attribute("app.reindex.indexed", summary["indexed"])
        return {"doc_id": body.doc_id, "reindex": summary}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    with telemetry.tracer.start_as_current_span("documents.revoke", kind=SpanKind.SERVER,
                                                 record_exception=False) as span:  # o 422 traz trecho do documento
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.doc_id", doc_id)
        if not knowledge.delete_document(tenant_id, doc_id):
            raise HTTPException(status_code=404, detail="documento não encontrado")
        summary = knowledge.reindex(tenant_id)
        span.set_attribute("app.reindex.removed", summary["removed"])
        return {"doc_id": doc_id, "reindex": summary}
