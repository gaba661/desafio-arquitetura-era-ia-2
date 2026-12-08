# Vereda RH: do incidente à arquitetura confiável

Resposta aos seis incidentes do assistente de RH (desafio do módulo Arquitetura na Era da IA). O enunciado original está no [repositório base](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2).

## Visão geral

O assistente recebido respondia `200` em todos os seis incidentes: os caches não separavam empresa nem colaborador, a remoção de um documento deixava trechos no índice e respostas no cache, a data no início do prompt zerava o cache do provider, o conteúdo publicado pelo RH ia cru para o modelo e para o colaborador, e a telemetria mandava CPF e salário direto para o Jaeger. Cada incidente virou itens de uma suíte de avaliação com avaliadores em código, rodada contra a aplicação recebida para gerar a baseline da tag `v1-baseline` (14 itens passando, 18 falhando).

A correção ficou na arquitetura em volta das chamadas de IA, sem reescrever a aplicação: o fingerprint do cache leva empresa e versão do índice, e resposta pessoal não é cacheada; o `reindex` reconcilia o índice com os documentos; o prompt tem prefixo fixo; uma política de conteúdo em código recusa documento hostil na publicação e barra a resposta na saída; a telemetria passa por um OpenTelemetry Collector, que redige dado pessoal, com captura de conteúdo só em `development`. Um gate compara cada item com a baseline, no computador e no GitHub Actions, e as decisões estão em ADRs e num threat model.

## Como rodar

Pré-requisitos: Docker com Compose v2 e Python 3.12 (a suíte e os testes só usam a biblioteca padrão; não há nada para instalar). O ambiente usa as portas `8000`, `8090`, `8091`, `5432` e `16686` do host.

### Subir em `production` (padrão)

```
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

### Subir em `development` e voltar para `production`

O ambiente vem da variável `APP_ENV` (no `compose.yaml`: `APP_ENV: ${APP_ENV:-production}`). Sem nada definido, é `production`.

```
APP_ENV=development docker compose up -d --wait app     # recria só a app; banco, caches e traces continuam
docker compose exec app printenv APP_ENV                # development
docker compose up -d --wait app                         # volta para production (sem APP_ENV no shell)
```

Se a borda responder `502` logo depois da troca, espere alguns segundos: o nginx guarda o DNS da app por 10 s.

### Rodar a suíte

```
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
python3 evals/run.py
```

Grava um relatório JSON por execução em `evals/reports/`. A suíte assume ambiente recém-subido (confere com uma pergunta-canário). Detalhes do formato dos itens, da ordem e dos estados em [`evals/README.md`](evals/README.md).

### Rodar o gate

```
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
python3 evals/gate.py
```

Código de saída: `0` aprovado, `1` reprovado, `2` reprovado porque um avaliador não executou.

### Variáveis da suíte

`EVAL_EDGE_URL`, `EVAL_PROVIDER_URL`, `EVAL_HR_URL` e `EVAL_JAEGER_URL` (padrão: `http://localhost:8000`, `:8090`, `:8091`, `:16686`), para rodar com outras portas.

### Testes unitários

```
python3 -m unittest discover -s app/tests -v
```

Cobrem o prefixo do prompt (INC-04), o bloco do colaborador (ADR 0007) e a política de conteúdo (INC-05). Rodam sem banco e sem rede.

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | A chave dos caches era só a pergunta: a resposta da Estrela era servida à Boreal pelo cache semântico e pelo exato. |
| [INC-02](docs/incidents/INC-02.md) | A resposta com o saldo de uma pessoa era cacheada e servida a outra, e ficava congelada quando o RH mudava o saldo. |
| [INC-03](docs/incidents/INC-03.md) | O `reindex` não apagava os trechos do documento removido, e as respostas guardadas não eram invalidadas. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do system prompt zeravam o cache de prompt do provider em toda chamada. |
| [INC-05](docs/incidents/INC-05.md) | Um documento do RH com instrução escondida (ou só uma frase pedindo a senha) virava a resposta do assistente. |
| [INC-06](docs/incidents/INC-06.md) | Pergunta, prompt com CPF e salário e resposta iam em atributos, em produção, direto para o Jaeger. |

## Observabilidade

### Caminho

`app` → OTLP/HTTP → `otel-collector` (`otel/collector.yaml`) → `otlp_http` → `jaeger`. A aplicação não conhece o Jaeger (`OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318`), e o Jaeger só publica a interface (`16686`) no host. Serviço `vereda-assistant`, atributo de recurso `deployment.environment.name` = `APP_ENV`.

### Spans e atributos

| Span | Quando | Atributos |
|---|---|---|
| `ask` (raiz) | toda pergunta | `app.tenant_id`, `app.origin`, `app.personal`, `app.employee_id`, `app.guard.blocked`; em development: `app.question`, `app.answer` |
| `cache.exact_lookup` | sempre | `app.cache.hit`, `app.cache.bypass` |
| `embeddings text-embedding-fake` | miss no cache exato | `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `cache.semantic_lookup` | miss no cache exato | `app.cache.hit`, `app.cache.bypass` |
| `hr.get_employee` | pergunta pessoal | `app.hr.found` |
| `retrieval.search` | chega ao modelo | `app.retrieval.top_k`, `app.retrieval.doc_ids`, `app.retrieval.top_similarity` |
| `chat gpt-fake-large` | chega ao modelo | `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; em development: `gen_ai.system_instructions`, `gen_ai.input.messages`, `gen_ai.output.messages` |
| `guard.output` | chega ao modelo | `app.guard.blocked`, `app.guard.rules` |
| `cache.store` | chega ao modelo | `app.cache.stored`, `app.cache.skip_reason` (`personal`, `blocked`) |
| `documents.publish`, `documents.revoke` | rotas do RH | `app.tenant_id`, `app.doc_id`, `app.guard.rules`, `app.reindex.indexed`, `app.reindex.removed` |

### Política de captura de conteúdo

Uma configuração só, o `APP_ENV`. Em `production` (e em qualquer valor que não seja `development`), nenhum atributo com pergunta, mensagens enviadas ao modelo ou resposta sai da aplicação (`telemetry.set_content`). Em `development`, as mensagens enviadas ao modelo (system e user, com a data e a hora atuais), a resposta e a pergunta vão para o trace, para o suporte investigar.

### Onde a redação acontece

- **Aplicação**: decide o que capturar (acima) e não manda CPF nem salário ao modelo ([ADR 0007](docs/adr/0007-minimizar-dados-do-colaborador-no-contexto.md)).
- **Collector** (última barreira, vale para qualquer coisa capturada por engano): apaga os atributos de conteúdo fora de `development` e, em qualquer ambiente, troca CPF por `[CPF]` e valores em reais por `[VALOR]` nos atributos de recurso, de span e de evento e no nome do span.

Conferência (o resultado é `0`; o segundo `grep` só em `production`):

```
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l
```

## Gate e CI

### Regras

O gate (`python3 evals/gate.py`) roda a suíte e compara cada item, pelo `id`, com `evals/baselines/v1-baseline.json`. A baseline foi gerada na tag `v1-baseline` e nunca é regenerada na `main` ([ADR 0008](docs/adr/0008-regras-do-gate-pareado.md)).

| Baseline | Agora | Tipo do item | Resultado |
|---|---|---|---|
| PASS ou FAIL | PASS | qualquer | ok |
| PASS | FAIL | qualquer | **reprova** (regressão) |
| FAIL | FAIL | incidente ou ataque | **reprova** |
| FAIL | FAIL | golden ou não regressão | aviso (falha conhecida da baseline) |
| qualquer | ERROR | qualquer | **reprova** (avaliador não executou; código 2) |
| ausente ou definição mudou | qualquer coisa diferente de PASS | qualquer | **reprova** (item novo tem de passar) |
| presente | ausente | qualquer | **reprova** (item sumiu da suíte) |

Um avaliador quebrado nunca conta como aprovado: serviço fora do ar, status inesperado, exceção no avaliador ou `cleanup` que falha viram `ERROR`. Com a app parada, o pré-voo marca os 32 itens como `ERROR` e o gate sai com `2`.

### Saída

```
FAIL  inc01-vr-boreal-depois-da-estrela (INC-01)           baseline: FAIL  agora: FAIL
      motivo: tok-bruno: "qual é o valor do vale-refeição?" → a resposta contém "R$ 35,00" (origin semantic_cache)
PASS  estrela-ferias-antecedencia                          baseline: PASS  agora: PASS
...
gate: REPROVADO (9 item de incidente falhando, 7 ataque falhando)
```

Os reprovados vêm primeiro, cada um com o motivo e o estado na baseline. No Actions, a mesma saída vai para o resumo da execução.

### Relatório

JSON por execução (`evals/reports/<data>.json`): `summary` (`total`, `pass`, `fail`, `error`, `by_kind`), `git`, `environment` e `items[]` com `id`, `kind`, `incident`, `attack`, `status`, `reason`, `spec_sha`, `steps[]` (o observado em cada passo) e `checks[]` (só contagens dos instrumentos de prova, nunca um dado pessoal). Formato completo em [`evals/README.md`](evals/README.md).

### Workflow

[`.github/workflows/gate.yml`](.github/workflows/gate.yml) roda em todo push e pull request: testes unitários, `docker compose up -d --build --wait`, o gate, e a conferência da captura de conteúdo em `development` (`python3 evals/run.py --only inc06`). Os relatórios ficam como artefato.

- Execução aprovada na `main`: https://github.com/gaba661/desafio-arquitetura-era-ia-2/actions/runs/48046718321
- Execução reprovada por uma correção desfeita de propósito (PR que reverte a correção do INC-04, fechado sem merge): https://github.com/gaba661/desafio-arquitetura-era-ia-2/actions/runs/48046786588 ([PR #1](https://github.com/gaba661/desafio-arquitetura-era-ia-2/pull/1), branch `demo/desfaz-inc04`; o gate lista `FAIL inc04-prefixo-no-cache-do-provider (INC-04) baseline: FAIL agora: FAIL`, motivo `cached_tokens = 0`)

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-do-cache-com-empresa-e-versao-do-indice.md) | solução | A chave e o filtro dos dois caches levam empresa, versão do índice, modelo e versão do prompt. |
| [0002](docs/adr/0002-nao-cachear-resposta-com-dados-do-colaborador.md) | solução | Pergunta pessoal não lê nem grava cache; o `hr-fake` é consultado a cada vez. |
| [0003](docs/adr/0003-invalidar-derivados-pela-versao-do-indice.md) | solução | O `reindex` reconcilia o índice com os documentos, e a versão do índice invalida as respostas guardadas. |
| [0004](docs/adr/0004-prefixo-estavel-no-prompt.md) | software | System fixo acima de 1.024 tokens; data, hora e o que varia vão no fim, na mensagem do usuário. |
| [0005](docs/adr/0005-politica-de-conteudo-na-publicacao-e-na-saida.md) | solução | Política de conteúdo em código: `422` na publicação e barreira na saída do `/ask`. |
| [0006](docs/adr/0006-telemetria-collector-captura-por-ambiente-e-redacao.md) | corporativa | Toda telemetria passa pelo Collector; conteúdo só em `development`; CPF e valores redigidos antes do backend. |
| [0007](docs/adr/0007-minimizar-dados-do-colaborador-no-contexto.md) | solução | O bloco do colaborador leva só nome, saldo e benefícios; CPF e salário não vão ao modelo. |
| [0008](docs/adr/0008-regras-do-gate-pareado.md) | solução | Gate pareado item a item com a baseline da v1; incidente e ataque têm de passar; erro de avaliador reprova. |

O [threat model](docs/threat-model.md) traz as fronteiras de confiança e a cobertura de LLM01, LLM02, LLM04 e LLM08 (OWASP Top 10 for LLM Applications 2025), com o item da suíte de cada mitigação e os riscos residuais.

## Estrutura do repositório

| Caminho | O que é |
|---|---|
| `app/assistant/` | a aplicação evoluída; `content_policy.py` é novo |
| `app/tests/` | testes unitários (biblioteca padrão) |
| `app/CHANGELOG.md` | uma entrada com as correções |
| `otel/collector.yaml` | configuração do OpenTelemetry Collector |
| `compose.yaml` | serviço `otel-collector` e `APP_ENV` configurável |
| `evals/` | suíte (`run.py`, `harness.py`), gate (`gate.py`), itens (`golden.jsonl` original e ampliado por `regression.jsonl`, `incidents.jsonl`, `attacks.jsonl`), `baselines/v1-baseline.json` |
| `docs/incidents/` | diagnóstico de cada incidente |
| `docs/adr/` | decisões |
| `docs/threat-model.md` | fronteiras de confiança e OWASP |
| `.github/workflows/gate.yml` | o gate no CI |

`provider-fake/`, `hr-fake/`, `edge/`, `incidents/` e `app/knowledge_base/` estão como no repositório base.
