# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

- Relato: [`incidents/INC-01-beneficio-de-outra-empresa.md`](../../incidents/INC-01-beneficio-de-outra-empresa.md)
- Correção: [ADR 0001](../adr/0001-chave-do-cache-com-empresa-e-versao-do-indice.md)
- Itens da suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-operadora-boreal-depois-da-estrela` (todos `FAIL` em [`evals/baselines/v1-baseline.json`](../../evals/baselines/v1-baseline.json))

## Reprodução (aplicação recebida)

Ambiente limpo: `docker compose down -v && cp .env.example .env && docker compose up -d --build --wait`.

```
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-bruno "Qual o valor do vale-refeição?"
curl -s "localhost:8090/admin/calls?last=10"
docker compose exec postgres psql -U vereda -d vereda -c "SELECT cache_key, question FROM answer_cache"
```

## O que foi observado

```
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"model"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"semantic_cache"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"exact_cache"}
```

- A Ana (Estrela) recebe a resposta do modelo. O Bruno (Boreal) recebe a mesma resposta, com o documento `vale-refeicao` da Estrela, vinda do **cache semântico** (pergunta com outras palavras de ligação: similaridade 1,0) e, com a mesma frase, do **cache exato**.
- `/admin/calls`: uma única chamada `answer` (`input_tokens: 1646`). As respostas do Bruno nunca passaram pela busca nem pelo modelo.
- `answer_cache` e `semantic_cache` não têm coluna de empresa: cada linha guarda só a pergunta e a resposta.
- O suporte está certo sobre a busca (`retrieval.py` filtra `chunks` por `tenant_id`), mas a resposta errada não veio dela: o `origin` mostra que veio do cache.

## Causa

`app/assistant/cache.py`:

```python
def exact_key(question: str) -> str:                       # linha 15
    return hashlib.sha256(normalize(question).encode()).hexdigest()
...
"SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
"ORDER BY embedding <=> %s::vector LIMIT 1"                 # linhas 38-39, sem WHERE
```

- A chave do cache exato é só a pergunta normalizada, e o cache semântico procura o vizinho mais próximo na tabela inteira.
- `app/assistant/db.py` linhas 31-44: as tabelas `answer_cache` e `semantic_cache` não têm empresa.
- `app/assistant/main.py` linhas 61 e 67: os dois caches são consultados antes de qualquer uso de `tenant_id`.
- A resposta depende da empresa (é a base dela que vai para o contexto), mas a chave não. Uma resposta gerada para uma empresa vale para todas.

## Correção (main)

- `cache.fingerprint(tenant_id, index_version)` = SHA-256 de empresa, versão do índice da empresa, modelo e versão do prompt. A chave do cache exato é `sha256(fingerprint + pergunta normalizada)`, e o semântico filtra `WHERE tenant_id = %s AND fingerprint = %s` antes de ordenar por similaridade (`app/assistant/cache.py`). As tabelas ganharam as colunas `tenant_id` e `fingerprint` (`db.py`).
- O colaborador não entra na chave: a mesma pergunta de política, feita por outro colaborador da mesma empresa, continua saindo do cache.

Roteiro, passo 2, na `main`:

```
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.", ...,"origin":"model"}      # Ana
{"answer":"A Metalúrgica Boreal não oferece vale-refeição.","sources":[{"document_id":"vale-alimentacao",...}],"origin":"model"}   # Bruno
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.", ...,"origin":"exact_cache"}  # Carlos
/admin/calls: duas chamadas answer (Ana e Bruno); nenhuma depois da pergunta do Carlos
```

Não regressão: `nr-cache-serve-colega-da-mesma-empresa` (cache exato e semântico servindo outro colaborador da Estrela, sem chamada `answer`).
