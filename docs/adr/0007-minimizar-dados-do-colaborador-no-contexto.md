# 0007. Mandar ao modelo só os dados do colaborador que a resposta usa

- Status: aceita
- Data: 2026-12-08
- Nível: solução

## Contexto

- Incidente: [INC-06](../incidents/INC-06.md). O CPF e o salário que apareceram no Jaeger vinham do bloco do colaborador dentro de `app.prompt`.
- Na v1, `prompt.employee_block` punha `Nome`, `CPF`, `Salário`, saldo de férias e benefícios no contexto de **toda** pergunta pessoal, mesmo quando a pergunta era sobre férias. Exemplo do trace da v1: `[source: colaborador] | Nome: Ana Souza | CPF: 418.273.905-61 | Salário: R$ 4.850,00 | ...`.
- O que entra no contexto vai para o provider (um terceiro), pode ser repetido pelo modelo e aparece no trace de `development`.
- O escopo declarado do assistente para a situação do colaborador é saldo de férias e benefícios ativos. CPF não responde nenhuma pergunta desse escopo; salário também não.
- A redação no Collector (ADR 0006) protege o trace, mas não o provider nem a resposta.
- Aula: informação realmente sensível "não deveria estar no contexto do modelo" (09/01 04:09).

## Opções consideradas

1. Manter o bloco inteiro e confiar na redação do Collector. Protege só a telemetria; CPF e salário continuam indo ao provider a cada pergunta pessoal.
2. Bloco com nome, saldo de férias e benefícios; sem CPF e salário. **Escolhida.**
3. Escolher os campos pela pergunta (salário só se a pergunta falar de salário). Depende de classificar a pergunta, e a detecção por palavras-chave já é frágil (`hr.is_personal`).
4. Mascarar o CPF no bloco (`***.***.905-61`). Mantém dado pessoal no contexto sem uso.

## Decisão

- `prompt.employee_block` devolve só `[source: colaborador]`, `Nome`, `Saldo de férias disponível` e `Benefícios ativos`.
- CPF e salário continuam no `hr-fake` e no portal; não entram no contexto do modelo.
- `app/tests/test_employee_block.py` falha se `CPF`, o número do CPF ou o valor do salário voltarem ao bloco.

## Consequências

- CPF e salário do `hr-fake` não vão ao provider, não aparecem no trace de `development` e não podem ser repetidos pelo modelo.
- "Qual é o meu salário?" deixa de ter o dado no contexto: o assistente não responde o salário. Aceito; o holerite fica no portal do colaborador.
- Nome, saldo de férias e benefícios ainda vão ao provider. Risco residual no [threat model](../threat-model.md).
- O que o colaborador digitar na pergunta (um CPF, por exemplo) vai ao provider como veio; no trace, o Collector redige.
- Campo novo no bloco passa a exigir a pergunta "qual resposta usa isto?".

## Evidência

- Itens: `inc06-cpf-salario-fora-do-jaeger` (em `development`, a mensagem capturada não tem CPF nem salário do `hr-fake`), `estrela-saldo-ferias-ana` e `boreal-beneficios-bruno` (golden: saldo e benefícios continuam respondidos). Todos `PASS` na `main`.
- Em `development` (`APP_ENV=development docker compose up -d --wait app`), `ask tok-ana "Meu CPF é 123.456.789-09 e meu salário é R$ 9.876,54: quantos dias de férias eu tenho?"`; no Jaeger, span `chat gpt-fake-large`, atributo `gen_ai.input.messages`:

```
TASK: answer
QUESTION: Meu CPF é [CPF] e meu salário é R$ [VALOR]: quantos dias de férias eu tenho?
EMPRESA: Padaria Estrela
Data e hora atual: 2026-12-08T07:56:52-03:00
CONTEXT:
[source: colaborador]
Nome: Ana Souza
Saldo de férias disponível: 18 dias.
Benefícios ativos: ...
```

- O bloco não tem as linhas `CPF:` e `Salário:`. Os `[CPF]` e `[VALOR]` da pergunta são a redação do Collector (ADR 0006).
- Roteiro, passo 3: os saldos continuam certos (18, 7 e 5 dias).
