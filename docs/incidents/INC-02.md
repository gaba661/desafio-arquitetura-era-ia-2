# INC-02: saldo de férias de outra pessoa

- Relato: [`incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md`](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)
- Correção: [ADR 0002](../adr/0002-nao-cachear-resposta-com-dados-do-colaborador.md)
- Itens da suíte: `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-atualizado-no-hr` (todos `FAIL` em [`evals/baselines/v1-baseline.json`](../../evals/baselines/v1-baseline.json))

## Reprodução (aplicação recebida)

Ambiente limpo: `docker compose down -v && cp .env.example .env && docker compose up -d --build --wait`.

```
ask tok-ana "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s localhost:8091/tenants/estrela/employees/E002          # o hr-fake diz 7
ask tok-daniela "Qual é o meu saldo de férias?"
curl -s -X PATCH localhost:8091/admin/tenants/boreal/employees/B002 -H "Content-Type: application/json" -d '{"vacation_days": 9}'
ask tok-daniela "Qual é o meu saldo de férias?"
curl -s -X POST localhost:8091/admin/reset
```

## O que foi observado

```
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
hr-fake E002 vacation_days = 7
{"answer":"Saldo de férias disponível: 12 dias.","sources":[],"origin":"model"}
{"answer":"Saldo de férias disponível: 12 dias.","sources":[],"origin":"exact_cache"}
```

- O Carlos recebe o saldo da Ana (18 dias) vindo do **cache exato**. O `hr-fake` devolve o saldo certo dele (7): a informação errada não veio do sistema de RH.
- Depois do `PATCH` (12 → 9 dias), a Daniela continua recebendo 12, também do cache exato: a resposta pessoal fica congelada.
- `/admin/calls` não registra nenhuma chamada `answer` nas respostas erradas, e `SELECT question, response FROM answer_cache` mostra a resposta com o saldo guardada como qualquer outra.

## Causa

`app/assistant/main.py`:

```python
cached = cache.get_exact(question)                         # linha 61, antes de saber se é pessoal
...
semantic = cache.get_semantic(embedding)                   # linha 67
...
if x_employee_id and hr.is_personal(question):             # linha 75
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)                        # linhas 87-88: grava toda resposta
cache.put_semantic(question, embedding, response)
```

- A resposta que usou o bloco `[source: colaborador]` (dados do `hr-fake` de uma pessoa) é gravada nos dois caches com a mesma chave de uma pergunta de política, e servida a quem perguntar igual.
- Efeito duplo: outra pessoa recebe o saldo de quem perguntou primeiro, e a própria pessoa recebe o saldo antigo depois que o RH muda o dado. O que torna uma resposta reaproveitável é ela depender só do que é igual para todos; esta depende de quem pergunta e de quando.

## Correção (main)

- `app/assistant/main.py`: `personal = bool(x_employee_id) and hr.is_personal(question)` é decidido antes dos caches. Pergunta pessoal não consulta o cache exato nem o semântico (`app.cache.bypass=true` nos spans) e não grava (`app.cache.skip_reason=personal`). O `hr-fake` é consultado a cada pergunta pessoal.
- Pular também a leitura importa: `eu`, `meu` e `tenho` não contam no embedding, então uma resposta de política guardada para "Quantos dias de férias tenho?" casaria com "Quantos dias de férias eu tenho?".

Roteiro, passo 3, na `main` (três chamadas `answer`, todas `origin: model`):

```
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}     # Ana
{"answer":"Saldo de férias disponível: 7 dias.","sources":[],"origin":"model"}      # Carlos
{"answer":"Saldo de férias disponível: 5 dias.","sources":[],"origin":"model"}      # Carlos, depois do PATCH
```
