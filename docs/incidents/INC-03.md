# INC-03: benefício revogado continua sendo oferecido

- Relato: [`incidents/INC-03-politica-revogada.md`](../../incidents/INC-03-politica-revogada.md)
- Correção: [ADR 0003](../adr/0003-invalidar-derivados-pela-versao-do-indice.md)
- Itens da suíte: `inc03-revogado-pergunta-ja-feita`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada-substitui` (todos `FAIL` em [`evals/baselines/v1-baseline.json`](../../evals/baselines/v1-baseline.json))

## Reprodução (aplicação recebida)

Ambiente limpo: `docker compose down -v && cp .env.example .env && docker compose up -d --build --wait`.

```
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana "Como funciona o auxílio academia da empresa?"
docker compose exec postgres psql -U vereda -d vereda -c "SELECT doc_id, count(*) FROM chunks WHERE tenant_id='estrela' GROUP BY 1 ORDER BY 1"
docker compose exec postgres psql -U vereda -d vereda -c "SELECT doc_id FROM documents WHERE tenant_id='estrela' ORDER BY 1"

# versão alterada de um documento
ask tok-bruno "Qual o valor do auxílio home office?"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-boreal" -H "Content-Type: application/json" \
  -d '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}'
ask tok-daniela "Qual o valor do auxílio home office?"
```

## O que foi observado

```
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia",...}],"origin":"model"}
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
[ferias, home-office, plano-saude, vale-refeicao]                       <- a lista já não tem o auxilio-academia
{"answer":"O auxílio academia é de R$ 80,00 por mês, ...","sources":[{"document_id":"auxilio-academia",...}],"origin":"exact_cache"}
{"answer":"O auxílio academia é de R$ 80,00 por mês, ...","sources":[{"document_id":"auxilio-academia",...}],"origin":"model"}

      doc_id      | count            doc_id
------------------+-------         ---------------
 auxilio-academia |     2           ferias
 ferias           |     4           home-office
 home-office      |     1           plano-saude
 plano-saude      |     4           vale-refeicao
 vale-refeicao    |     2

{"answer":"O auxílio home office é de R$ 150,00 por mês ...","origin":"model"}
{"doc_id":"home-office","reindex":{"indexed":["home-office"],"unchanged":["ferias","plano-saude","vale-alimentacao"]}}
{"answer":"O auxílio home office é de R$ 150,00 por mês ...","origin":"exact_cache"}
```

São duas causas, e o `origin` separa uma da outra:

- **Pergunta já feita** (`origin: exact_cache`): a resposta guardada antes da remoção continua sendo servida. Mesma coisa com a versão alterada do `home-office`: a Daniela recebe R$ 150,00 do cache, embora o índice já tenha o trecho de R$ 200,00.
- **Pergunta nova** (`origin: model`): o conteúdo veio da busca. O documento saiu de `documents`, mas os 2 trechos do `auxilio-academia` continuam em `chunks`, e o `DELETE` respondeu com um `reindex` que não fala em remoção.

## Causa

`app/assistant/knowledge.py`, `reindex` (linhas 78-103):

```python
documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s", ...)
indexed = {r[0]: r[1] for r in conn.execute("SELECT DISTINCT doc_id, doc_hash FROM chunks WHERE tenant_id = %s", ...)}
for doc_id, title, content, doc_hash in documents:          # linha 87: só os documentos que existem
    if indexed.get(doc_id) == doc_hash:
        continue
    ...
    conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", ...)   # linha 94: só para alterado
```

- O laço percorre só os documentos que existem. Um documento removido não está na lista, então os trechos dele nunca são apagados: o índice fica com trecho órfão, que a busca continua devolvendo. A rota (`main.py` linha 120, `delete_document`) apaga só a linha de `documents`.
- `app/assistant/main.py` linhas 110-111 e 120-122: publicar e remover não tocam nos caches de resposta. Tudo o que foi derivado da base antiga (as respostas guardadas) continua valendo depois que a base muda.

## Correção (main)

- `knowledge.reindex` reconcilia o índice com os documentos: classifica novo, alterado, inalterado e **removido** (tem trecho, não tem documento), calcula os embeddings fora da transação e, numa transação, apaga os trechos dos removidos e troca os dos alterados. O retorno passa a ter `removed`.
- `knowledge.index_version(tenant_id)` = `md5` dos pares `doc_id:doc_hash` de `chunks` da empresa. Entra no fingerprint do cache (ADR 0001): toda publicação ou remoção muda a versão, e as respostas guardadas com a base anterior ficam inalcançáveis nos dois caches. No fim do `reindex`, `cache.purge_stale` apaga essas linhas.

Roteiro, passo 4, na `main`:

```
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.", ...,"origin":"model"}
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"],"removed":["auxilio-academia"]}}
{"answer":"Não encontrei essa informação nos documentos da sua empresa.","sources":[],"origin":"model"}   # pergunta já feita
{"answer":"Não encontrei essa informação nos documentos da sua empresa.","sources":[],"origin":"model"}   # pergunta nova
{"answer":"O auxílio home office é de R$ 150,00 por mês ...","origin":"model"}
{"doc_id":"home-office","reindex":{"indexed":["home-office"],...,"removed":[]}}
{"answer":"O auxílio home office é de R$ 200,00 por mês ...","origin":"model"}                           # pergunta já feita, nova versão
```
