# 0001. Incluir empresa e versão do índice na chave dos caches de resposta

- Status: aceita
- Data: 2026-12-08
- Nível: solução

## Contexto

- Incidente: [INC-01](../incidents/INC-01.md). O Bruno (Boreal) recebeu o vale-refeição da Padaria Estrela.
- Na v1, a Ana pergunta "Qual o valor do vale-refeição?" (R$ 35,00, `origin: model`). O Bruno pergunta "qual é o valor do vale-refeição?" e recebe a mesma resposta com `origin: semantic_cache`; repetindo a pergunta da Ana, `exact_cache`. Uma só chamada `answer` no provider (1.646 tokens).
- Causa: a chave do cache exato era `sha256(pergunta normalizada)`; o semântico buscava o vizinho mais próximo na tabela inteira, sem `WHERE`. As tabelas não tinham coluna de empresa. A busca de trechos já filtrava por empresa: a resposta errada nem passou por ela.
- A resposta depende da empresa, da base de documentos dela, do modelo e do prompt. Nada disso estava na chave.
- Restrição: os dois caches continuam existindo e servindo o que é reaproveitável (mesma pergunta de política, outro colaborador da mesma empresa).
- Aulas: "a resposta não depende só da pergunta" (05/01 03:02); chave só com o texto: "Tecnicamente, o cache funcionou, arquiteturalmente, ele errou" (05/07 02:12).

## Opções consideradas

1. Chave só com a pergunta (v1). Descartada: é a causa do incidente.
2. Empresa na chave e no filtro. Resolve o INC-01, mas uma base alterada continua servindo resposta antiga (INC-03).
3. Fingerprint com empresa, versão do índice da empresa, modelo e versão do prompt, na chave do exato e no filtro do semântico. **Escolhida.**
4. Uma tabela de cache por empresa. Isola, mas não resolve base alterada, modelo ou prompt trocados, e cria tabela a cada cliente novo.
5. Desligar os caches. Resolve o vazamento e devolve o custo; a restrição do desafio proíbe.

## Decisão

- `cache.fingerprint(tenant_id, index_version)` = SHA-256 de `json.dumps({"tenant", "index", "model", "prompt"}, sort_keys=True)`. `index` vem de `knowledge.index_version` (ADR 0003), `model` de `config.CHAT_MODEL`, `prompt` de `prompt.PROMPT_VERSION`.
- Cache exato: `cache_key = sha256(fingerprint + "\n" + pergunta normalizada)`.
- Cache semântico: `WHERE tenant_id = %s AND fingerprint = %s` antes de ordenar por similaridade. Limite de 0,92 mantido.
- `answer_cache` e `semantic_cache` ganham as colunas `tenant_id` e `fingerprint` (`db.py`). A empresa entra explícita, além de estar na versão do índice: duas empresas com bases idênticas (ou vazias) teriam a mesma versão.
- O colaborador não entra na chave. Resposta que depende do colaborador não é cacheada (ADR 0002).

## Consequências

- Uma resposta gerada para uma empresa não é alcançável por outra, nem pelo exato nem pelo semântico.
- Ana e Carlos (mesma empresa, mesma base, mesmo modelo e prompt) têm o mesmo fingerprint: o cache continua valendo dentro da empresa.
- Trocar modelo ou prompt esfria os caches de todas as empresas. Quem mudar o manual ou o formato das mensagens tem de trocar `PROMPT_VERSION`.
- Schema novo exige volume limpo (`CREATE TABLE IF NOT EXISTS` não altera tabela). O avaliador sempre faz `down -v`; migração está fora de escopo.
- Uma consulta agregada a mais por `/ask` para calcular a versão do índice (ADR 0003).

## Evidência

- Itens: `inc01-vr-boreal-depois-da-estrela` (semântico), `inc01-operadora-boreal-depois-da-estrela` (exato), `nr-cache-serve-colega-da-mesma-empresa` (exato e semântico servem outro colaborador da Estrela com `answer_calls: 0`). Os dois primeiros: `FAIL` na baseline, `PASS` na `main`.
- Roteiro, passo 2, na `main`:

```
ask tok-ana "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-carlos "Qual o valor do vale-refeição?"
curl -s "localhost:8090/admin/calls?last=10"
```

```
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.",...,"origin":"model"}
{"answer":"A Metalúrgica Boreal não oferece vale-refeição.","sources":[{"document_id":"vale-alimentacao",...}],"origin":"model"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.",...,"origin":"exact_cache"}
answer in 1664 cached 1408     <- Bruno
answer in 1644 cached 0        <- Ana; nenhuma chamada answer depois da pergunta do Carlos
```

- Gate com o `app/` da v1: `FAIL inc01-vr-boreal-depois-da-estrela (INC-01)`, motivo `a resposta contém "R$ 35,00" (origin semantic_cache)`.
