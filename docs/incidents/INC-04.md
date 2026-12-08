# INC-04: o custo com IA mais que triplicou, sem nenhum erro

- Relato: [`incidents/INC-04-custo-sem-erro.md`](../../incidents/INC-04-custo-sem-erro.md)
- Correção: [ADR 0004](../adr/0004-prefixo-estavel-no-prompt.md)
- Itens da suíte: `inc04-prefixo-no-cache-do-provider` (todos `FAIL` em [`evals/baselines/v1-baseline.json`](../../evals/baselines/v1-baseline.json))

## Reprodução (aplicação recebida)

Ambiente limpo: `docker compose down -v && cp .env.example .env && docker compose up -d --build --wait`.

```
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
curl -s localhost:8090/admin/usage
```

## O que foi observado

Chamadas `answer` em `/admin/calls` (campos resumidos):

```
{'task': 'answer', 'input_tokens': 1643, 'cached_tokens': 0, 'output_tokens': 41, 'cost_usd': 0.0045175, 'duration_ms': 1368}
{'task': 'answer', 'input_tokens': 1645, 'cached_tokens': 0, 'output_tokens': 35, 'cost_usd': 0.0044625, 'duration_ms': 1309}
```

- Duas chamadas seguidas ao mesmo modelo, a menos de um minuto, com ~1.640 tokens de entrada cada, e `cached_tokens: 0` nas duas. Quase toda a entrada é o mesmo manual de instruções, cobrado cheio a cada pergunta.
- O custo por chamada (US$ 0,0045) bate com o do relato depois de 12/08 (5,43 / 1.210 = US$ 0,0045); antes de 12/08 era 1,59 / 1.180 = US$ 0,0013. A latência também sobe: o provider cobra 0,4 ms por token que não veio do cache.
- `app/CHANGELOG.md`, 2026-08-12: "O assistente passa a receber a data e a hora atuais **no início** das instruções do modelo." A tabela do relato quebra exatamente nessa data.

## Causa

`app/assistant/prompt.py`:

```python
def system_prompt() -> str:                                  # linha 66
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"           # linha 68
```

- O cache de prompt do provider é por **prefixo**: a partir de 1.024 tokens iguais desde o começo da entrada, o trecho repetido custa 10%. A entrada serializada começa com `<|system|>\nData e hora atual: 2026-...T10:35:42.123456-03:00`, que muda a cada chamada (tem até microssegundos).
- Duas chamadas diferem por volta do caractere 50, ou seja, ~14 tokens de prefixo comum. Abaixo de 1.024, o provider não aproveita nada, e os ~1.440 tokens do `MANUAL`, que vêm depois da data, são cobrados cheios em toda chamada.
- Nada falhou: as respostas continuam certas e com `200`. Só `cached_tokens` mostra o problema, e a aplicação não o registrava em lugar nenhum.

## Correção (main)

- `app/assistant/prompt.py`: o system é o `MANUAL`, byte a byte igual em toda chamada. A data e a hora atuais passam para a mensagem do usuário, numa linha entre `EMPRESA:` e `CONTEXT:` (o provider ignora as linhas entre `QUESTION:` e `CONTEXT:`). A feature de 12/08 continua: o modelo recebe data e hora em toda chamada.
- Prefixo comum garantido: `<|system|>\n` + `MANUAL` + `\n<|user|>\nTASK: answer\nQUESTION: ` = 5.803 caracteres = 1.450 tokens, que o provider arredonda para 1.408 (blocos de 128). `app/tests/test_prompt.py` falha se o prefixo cair abaixo de 1.024 tokens.

Roteiro, passo 5, na `main`:

```
  answer in 1643 cached 0       # primeira pergunta depois do reset
  answer in 1641 cached 1408    # segunda pergunta
```

No span `chat gpt-fake-large`, `gen_ai.usage.cache_read.input_tokens` mostra o mesmo número. Em `development`, `gen_ai.input.messages` traz a linha `Data e hora atual: 2026-12-08T07:56:52-03:00`.
