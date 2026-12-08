"""Cache de respostas: exato (chave pela pergunta) e semântico (pgvector).

A chave não é só a pergunta (ADR 0001): a resposta depende da empresa, da versão do índice da
empresa (ADR 0003), do modelo e do prompt, e tudo isso entra num fingerprint que separa as linhas
dos dois caches. Quando a base muda, a versão do índice muda e as respostas antigas ficam inalcançáveis.
"""

import hashlib
import json
import re

from psycopg.types.json import Jsonb

from . import config, db, prompt


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def fingerprint(tenant_id: str, index_version: str) -> str:
    """Tudo de que uma resposta reaproveitável depende, além da pergunta."""
    parts = {"tenant": tenant_id, "index": index_version, "model": config.CHAT_MODEL, "prompt": prompt.PROMPT_VERSION}
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def exact_key(fp: str, question: str) -> str:
    return hashlib.sha256(f"{fp}\n{normalize(question)}".encode()).hexdigest()


def get_exact(fp: str, question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s",
                           (exact_key(fp, question),)).fetchone()
    return row[0] if row else None


def put_exact(tenant_id: str, fp: str, question: str, response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (cache_key, tenant_id, fingerprint, question, response) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (cache_key) DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
            (exact_key(fp, question), tenant_id, fp, question, Jsonb(response)),
        )


def get_semantic(tenant_id: str, fp: str, embedding: list[float]) -> tuple[dict, float] | None:
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "WHERE tenant_id = %s AND fingerprint = %s "
            "ORDER BY embedding <=> %s::vector LIMIT 1",
            (vector, tenant_id, fp, vector),
        ).fetchone()
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put_semantic(tenant_id: str, fp: str, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute("INSERT INTO semantic_cache (tenant_id, fingerprint, question, embedding, response) "
                     "VALUES (%s, %s, %s, %s::vector, %s)",
                     (tenant_id, fp, question, db.vector_literal(embedding), Jsonb(response)))


def purge_stale(tenant_id: str, fp: str) -> None:
    """Limpeza: apaga as respostas da empresa guardadas com um fingerprint que não é mais o atual."""
    with db.connect() as conn:
        conn.execute("DELETE FROM answer_cache WHERE tenant_id = %s AND fingerprint <> %s", (tenant_id, fp))
        conn.execute("DELETE FROM semantic_cache WHERE tenant_id = %s AND fingerprint <> %s", (tenant_id, fp))
