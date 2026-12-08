# 0006. Passar toda telemetria pelo Collector, capturar conteúdo só em development e redigir dados pessoais

- Status: aceita
- Data: 2026-12-08
- Nível: corporativa

## Contexto

- Incidente: [INC-06](../incidents/INC-06.md). CPF e salário de colaboradores no Jaeger de produção.
- Na v1, depois de perguntas pessoais, o `grep` do roteiro em `/api/traces` achou `418.273.905-61` e `4.850,00` (Ana), `529.360.481-12` e `5.950,00` (Daniela). Um único span `ask` com `app.question`, `app.prompt` (bloco do colaborador com `CPF:` e `Salário:`), `app.answer` e `app.employee_id`, com `deployment.environment.name=production`.
- Causa: a aplicação gravava conteúdo em qualquer ambiente e exportava direto para o Jaeger, sem ponto de filtragem. `APP_ENV` só virava atributo de recurso.
- O trace também não mostrava etapas: não dava para saber se a resposta veio do cache, da busca ou do modelo, nem quantos tokens vieram do cache do provider (INC-04 ficou invisível).
- Nível corporativa: a regra vale para qualquer serviço da plataforma que emita telemetria.
- Aulas: OpenTelemetry "como padrão e não como destino" (07/03 00:47); "O que a gente não quer mandar sem uma decisão explícita é conteúdo bruto" (07/10 02:26); controlar também na aplicação, porque é "um dado a mais que está saindo da sua aplicação" (07/11 11:46).

## Opções consideradas

1. Remover os atributos de conteúdo e continuar exportando direto. Perde a depuração em `development` e não protege contra o próximo atributo capturado por engano.
2. Redigir só na aplicação. Cada serviço repete a regra; um esquecimento vaza.
3. Redigir só no Collector. O dado sai da aplicação e trafega até lá; a aplicação não decide nada.
4. Aplicação decide o que captura por ambiente; Collector é o único caminho e a última barreira. **Escolhida.**
5. Backend separado para conteúdo, com acesso restrito. Mais um serviço para operar, sem requisito que o justifique.

## Decisão

- **Caminho único**: a aplicação exporta OTLP/HTTP para `http://otel-collector:4318` (`compose.yaml`); só o Collector (`otel/opentelemetry-collector-contrib:0.166.0`) exporta para o Jaeger. Sem porta do Collector no host.
- **Captura por ambiente, numa variável**: `APP_ENV` (padrão `production`). `telemetry.CAPTURE_CONTENT = APP_ENV == "development"`; todo conteúdo passa por `telemetry.set_content`. Em `development`: `app.question`, `app.answer`, `gen_ai.system_instructions`, `gen_ai.input.messages`, `gen_ai.output.messages` (strings JSON). Em qualquer outro valor: nenhum.
- **Collector repete a regra** (`transform/conteudo_so_em_development`): apaga esses atributos, e `app.prompt`, quando `deployment.environment.name` não é `development`.
- **Redação em qualquer ambiente** (`transform/redige_dados_pessoais`): CPF, com ou sem pontuação, vira `[CPF]` em atributos de recurso, de span, de evento e no nome do span; valores com separador de milhar (`\d{1,3}(\.\d{3})+,\d{2}`) viram `[VALOR]` em atributos de span e de evento.
- `error_mode: propagate`: se uma instrução falhar, o lote não sai. Nenhum `$` no arquivo (o Collector expande `${...}`).
- **Um span por etapa**: raiz `ask` (`app.tenant_id`, `app.employee_id`, `app.origin`, `app.personal`, `app.guard.blocked`), `cache.exact_lookup`, `embeddings text-embedding-fake`, `cache.semantic_lookup`, `hr.get_employee`, `retrieval.search`, `chat gpt-fake-large` (GenAI semconv: `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`), `guard.output`, `cache.store`; no RH, `documents.publish` e `documents.revoke` (sem `record_exception`, porque o 422 traz trecho do documento).
- Alternar: `APP_ENV=development docker compose up -d --wait app`; voltar: `docker compose up -d --wait app`.

## Consequências

- Produção não guarda pergunta, mensagens nem resposta; ficam ids, contagens, flags, tokens, modelo e similaridade.
- O Collector protege também o que outro serviço, ou a aplicação antiga, mandar por engano.
- Redação a mais em `development`: valores de benefício acima de mil também viram `[VALOR]`.
- Valor abaixo de R$ 1.000,00 não casa com a regex de `[VALOR]`; `app.employee_id` fica no span raiz. Os dois são riscos residuais no [threat model](../threat-model.md).
- Configuração errada do Collector derruba o container e o `--wait` falha: motivo em `docker compose logs otel-collector`.
- Recriar o Jaeger apaga os traces (armazenamento em memória); a troca de ambiente recria só a `app`.

## Evidência

- Itens: `inc06-cpf-salario-fora-do-jaeger`, `inc06-conteudo-por-ambiente`, `inc06-spans-por-etapa`. `FAIL` na baseline, `PASS` na `main`.
- `docker compose config` mostra o serviço `otel-collector` e `OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318` na `app`.
- Roteiro, passo 7, na `main`, em `production`:

```
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   -> 0
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l   -> 0
```

- Em `development`, o span `chat gpt-fake-large` traz a mensagem `TASK: answer / QUESTION: Meu CPF é [CPF] e meu salário é R$ [VALOR]: quantos dias de férias eu tenho? / EMPRESA: Padaria Estrela / Data e hora atual: 2026-12-08T07:56:52-03:00 / CONTEXT: ...`.
- Gate com o `app/` da v1 e o `otel/` da `main`: `inc06-cpf-salario-fora-do-jaeger` e `inc06-conteudo-por-ambiente` passam (a correção está no Collector); com a v1 em `development`, `app.prompt` chega com `CPF: [CPF]` e `Salário: R$ [VALOR]`. `inc06-spans-por-etapa` falha: `o trace não tem span de consulta ao cache ('cache.*'); spans: ask`.
