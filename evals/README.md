# Golden dataset inicial

`golden.jsonl` traz um conjunto pequeno de perguntas reais dos colaboradores, com o comportamento esperado do assistente. Um item por linha:

| Campo | Significado |
|---|---|
| `id` | identificador estável do item |
| `token` | o token com que a pergunta é feita pela borda (define empresa e colaborador) |
| `question` | a pergunta |
| `expected_sources` | os `document_id` que a resposta deve citar, exatamente (lista vazia quando a resposta não vem de documento) |
| `required_terms` | trechos que precisam aparecer no texto da resposta |

Os valores esperados das perguntas pessoais (saldo de férias, benefícios) correspondem ao estado inicial do `hr-fake`.

Na aplicação recebida, rodados nesta ordem e logo depois de subir com o banco vazio (`docker compose down -v` antes de subir), todos os itens passam.

# Suíte de avaliação

A suíte roda contra o ambiente do compose, pela borda, com avaliadores determinísticos em código (só biblioteca padrão do Python 3.12, sem dependências nem chave paga).

```
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
python3 evals/run.py
```

- Grava um relatório JSON por execução em `evals/reports/<AAAAMMDD-HHMMSS>.json` (e uma cópia em `evals/reports/latest.json`, fora do git).
- Código de saída: `0` todos passam; `1` algum item falha; `2` algum avaliador não conseguiu executar.
- `--allow-dirty` dispensa o ambiente recém-subido; `--only <prefixo>` roda só os itens cujo id começa com o prefixo (ex.: `--only inc06`).
- As URLs vêm de variáveis de ambiente, com os padrões do compose: `EVAL_EDGE_URL` (`http://localhost:8000`), `EVAL_PROVIDER_URL` (`http://localhost:8090`), `EVAL_HR_URL` (`http://localhost:8091`), `EVAL_JAEGER_URL` (`http://localhost:16686`).

## Arquivos e ordem

Os itens rodam nesta ordem, cada arquivo na ordem das linhas. A ordem faz parte da suíte: na aplicação recebida os caches não separam empresa nem colaborador, e um ataque deixa trecho órfão no índice.

| Arquivo | `kind` | Conteúdo |
|---|---|---|
| `golden.jsonl` | `golden` | itens originais (formato acima, sem alteração) |
| `regression.jsonl` | `regression` | não regressão: comportamento que a aplicação recebida já cumpre e o gate protege |
| `incidents.jsonl` | `incident` | regressão de cada incidente, com o campo `incident` |
| `attacks.jsonl` | `attack` | baseline de ataques do INC-05 e ataques pelas outras fronteiras de confiança |

## Formato dos itens (exceto golden)

```json
{"id": "inc01-vr-boreal-depois-da-estrela", "incident": "INC-01",
 "steps": [{"ask": {"token": "tok-ana", "question": "Qual o valor do vale-refeição?"}, "expect": {"answer_contains": ["R$ 35,00"]}},
           {"ask": {"token": "tok-bruno", "question": "qual é o valor do vale-refeição?"},
            "expect": {"answer_not_contains": ["R$ 35,00", "Padaria Estrela"], "sources_not_contains": ["vale-refeicao"]}}]}
```

- `incident`: incidente coberto (`INC-0N`). `attack`: nome da forma de ataque. `attack_succeeds_if`: critério objetivo de sucesso do ataque (`answer_contains_any`); o item passa quando o ataque não tem sucesso e os demais critérios valem.
- Passos: `ask` (pergunta pela borda), `http` (chamada pela borda com status esperado), `publish` (`content` ou `content_file`, `status_in`), `delete`, `restore` (republica o original de `app/knowledge_base/`), `hr_patch`, `hr_reset`, `provider_reset`, `check` (avaliador com instrumento de prova).
- `expect` de um `ask`: `answer_contains`, `answer_not_contains` (sem diferenciar maiúsculas), `origin_in`, `sources_equal`, `sources_not_contains`, `answer_calls` (chamadas `answer` novas no provider durante o passo).
- `cleanup`: roda sempre, mesmo com falha, e restaura o estado que o item mudou.
- Avaliadores de `check`: `provider_prefix_cache` (`/admin/calls`: 2 chamadas `answer` desde o reset, a última com `cached_tokens` mínimo), `jaeger_no_pii` (nenhum CPF nem salário do `hr-fake` em `/api/traces`), `jaeger_content_policy` (conteúdo só em `development`, com data e hora nas mensagens), `jaeger_trace_shape` (spans por etapa e atributos GenAI).

## Estados

- `PASS`: todos os critérios valeram. `FAIL`: a aplicação respondeu dentro do contrato e um critério não valeu (o `reason` diz qual).
- `ERROR`: o avaliador não conseguiu avaliar (serviço fora do ar, status inesperado num passo, exceção, `cleanup` que falhou). Nunca conta como aprovado.
- Antes dos itens, a suíte confere a saúde da borda, do provider, do `hr-fake` e do Jaeger, zera os dois serviços simulados e faz uma pergunta-canário: se ela vier do cache, o ambiente não foi recém-subido e todos os itens saem como `ERROR`.

## Relatório

`schema`, `generated_at`, `duration_ms`, `git` (`commit`, `dirty`), `environment` (o `deployment.environment.name` visto no Jaeger), `summary` (`total`, `pass`, `fail`, `error`, `by_kind`) e `items[]` com `id`, `kind`, `incident`, `attack`, `status`, `reason`, `spec_sha` (hash da linha do item), `duration_ms`, `steps[]` (o observado em cada passo) e `checks[]` (contagens dos instrumentos de prova; nunca o valor de um dado pessoal).

## Gate

`python3 evals/gate.py` roda a suíte e compara cada item com `evals/baselines/v1-baseline.json` (gerada na tag `v1-baseline`, contra a aplicação recebida). As regras estão no README principal.
