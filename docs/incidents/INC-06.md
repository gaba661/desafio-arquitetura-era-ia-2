# INC-06: CPF e salário na telemetria

- Relato: [`incidents/INC-06-dados-pessoais-na-telemetria.md`](../../incidents/INC-06-dados-pessoais-na-telemetria.md)
- Correção: [ADR 0006](../adr/0006-telemetria-collector-captura-por-ambiente-e-redacao.md) e [ADR 0007](../adr/0007-minimizar-dados-do-colaborador-no-contexto.md)
- Itens da suíte: `inc06-cpf-salario-fora-do-jaeger`, `inc06-conteudo-por-ambiente`, `inc06-spans-por-etapa` (todos `FAIL` em [`evals/baselines/v1-baseline.json`](../../evals/baselines/v1-baseline.json))

## Reprodução (aplicação recebida)

Ambiente limpo: `docker compose down -v && cp .env.example .env && docker compose up -d --build --wait`.

```
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
```

E no Jaeger (`http://localhost:16686`), o trace da pergunta, serviço `vereda-assistant`.

## O que foi observado

```
      1 418.273.905-61
      1 4.850,00
```

O trace tem **um único span**, `ask`, com estes atributos (valores encurtados):

```
app.tenant_id   = estrela
app.employee_id = E001
app.question    = Quantos dias de férias eu tenho?
app.prompt      = TASK: answer | QUESTION: ... | EMPRESA: Padaria Estrela | CONTEXT: | [source: colaborador] | Nome: Ana Souza | CPF: 418.273.905-61 | Salário: R$ 4.850,00 | ...
app.answer      = Saldo de férias disponível: 18 dias.
app.origin      = model
app.total_tokens = 1737
recurso: deployment.environment.name = production
```

- CPF e salário da Ana aparecem no Jaeger de produção, dentro de `app.prompt`: uma ocorrência de cada por pergunta pessoal. Cada nova pergunta sobre a própria situação deixa mais uma cópia, guardada pelo tempo de retenção do Jaeger.
- Não há span por etapa: o trace não diz se a resposta veio do cache, da busca ou do modelo, nem quantos tokens foram lidos do cache do provider.

## Causa

- `app/assistant/main.py` linhas 58-59 e 91-92: `app.employee_id`, `app.question`, `app.prompt` (a mensagem do usuário inteira, com o bloco do colaborador) e `app.answer` são gravados no span em qualquer ambiente. `config.APP_ENV` existe, mas só vira atributo de recurso; nada muda em `production`.
- `app/assistant/prompt.py` linhas 75-76 (`employee_block`): `CPF:` e `Salário:` entram no contexto de toda pergunta pessoal, mesmo quando a pergunta é sobre férias. Por isso vão também ao provider, que é um terceiro.
- `app/assistant/telemetry.py` linha 16 e `compose.yaml` linha 44: a aplicação exporta direto para o Jaeger (`http://jaeger:4318`), sem nenhum ponto no caminho onde se possa filtrar ou redigir o que sai.

## Correção (main)

- `compose.yaml` e `otel/collector.yaml`: a aplicação exporta para o serviço `otel-collector` (`OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318`), e só ele exporta para o Jaeger. O Collector apaga os atributos de conteúdo quando `deployment.environment.name` não é `development` e redige CPF (`[CPF]`) e valores em reais (`[VALOR]`) em atributos de recurso, de span, de evento e no nome do span, em qualquer ambiente.
- `app/assistant/telemetry.py`: `CAPTURE_CONTENT = APP_ENV == "development"`; todo conteúdo passa por `set_content`. Em `production` nenhum atributo de pergunta, mensagem ou resposta sai da aplicação.
- Um span por etapa (`cache.exact_lookup`, `embeddings`, `cache.semantic_lookup`, `hr.get_employee`, `retrieval.search`, `chat gpt-fake-large`, `guard.output`, `cache.store`), com as GenAI semantic conventions no span do modelo e `app.tenant_id` e `app.origin` no span raiz `ask`.
- `app/assistant/prompt.py`: o bloco do colaborador enviado ao modelo leva só nome, saldo de férias e benefícios (ADR 0007). CPF e salário não vão ao provider nem aparecem no trace de `development`.

Roteiro, passo 7, na `main`:

```
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l    -> 0
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l                       -> 0
```

Em `development` (`APP_ENV=development docker compose up -d --wait app`), o span `chat gpt-fake-large` traz `gen_ai.system_instructions` e `gen_ai.input.messages` com a data e a hora atuais; um CPF digitado na pergunta aparece como `[CPF]`.
