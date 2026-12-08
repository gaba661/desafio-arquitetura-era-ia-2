# 0004. Manter o prefixo do prompt estável: conteúdo fixo primeiro, variável no fim

- Status: aceita
- Data: 2026-12-08
- Nível: software

## Contexto

- Incidente: [INC-04](../incidents/INC-04.md). O custo com IA mais que triplicou, sem nenhum erro.
- Na v1, duas chamadas `answer` seguidas em `/admin/calls`: `input_tokens` 1.643 e 1.645, `cached_tokens: 0` nas duas, US$ 0,0045 e ~1,3 s cada (1.368 ms e 1.309 ms). O relato dá US$ 0,0045 por chamada depois de 12/08 e US$ 0,0013 antes.
- Causa (`prompt.py` da v1): `system_prompt()` devolvia `f"Data e hora atual: {now}\n\n{MANUAL}"`, com microssegundos. É a mudança de 12/08 do `CHANGELOG.md`.
- O cache do provider é por prefixo: a partir de 1.024 tokens iguais desde o começo da entrada, o trecho repetido custa 10% (US$ 0,25 contra 2,50 por milhão) e não soma latência. Com a data no começo, duas chamadas diferem por volta do caractere 50 (~14 tokens), e os ~1.440 tokens do manual são cobrados cheios em toda chamada.
- Restrição: o modelo continua recebendo a data e a hora atuais em toda chamada.
- Aulas: "Cache do provedor otimiza a chamada que ainda vai acontecer" (05/21 05:44); conteúdo fixo no começo do prompt e variável no final (05/22 01:14); "deu zero de cache read novamente [...] Porque eu mudei o início do meu prompt" (05/23 04:24).

## Opções consideradas

1. Data no início do system (v1). Descartada: é a causa.
2. Data no fim do system. Funciona, mas o system deixa de ser constante e não dá para testar igualdade.
3. System fixo; data e hora numa linha da mensagem do usuário. **Escolhida.**
4. Remover a data. Viola a restrição da feature de 12/08.
5. Truncar a data para o dia. Ainda quebra o prefixo à meia-noite e perde a hora.

## Decisão

- `system_prompt()` devolve `MANUAL`, byte a byte igual em toda chamada.
- A mensagem do usuário fica `TASK: answer`, `QUESTION: <pergunta em uma linha>`, `EMPRESA: <nome>`, `Data e hora atual: <ISO com segundos, -03:00>`, `CONTEXT:` e os blocos. O provider ignora as linhas entre `QUESTION:` e `CONTEXT:`.
- A pergunta é reduzida a uma linha (`" ".join(question.split())`): uma quebra de linha nela abriria um bloco de contexto falso (ver ADR 0005).
- Conta: prefixo comum entre duas chamadas quaisquer = `<|system|>\n` + `MANUAL` (5.759 caracteres) + `\n<|user|>\nTASK: answer\nQUESTION: ` = 5.803 caracteres ÷ 4 = 1.450 tokens, que o provider arredonda para baixo em blocos de 128: 11 × 128 = **1.408** tokens em cache. Folga sobre 1.024: ~1.700 caracteres de manual.
- `PROMPT_VERSION` foi trocada (entra no fingerprint do cache, ADR 0001).

## Consequências

- Segunda chamada em diante: 1.408 dos ~1.641 tokens de entrada em cache. Pela tabela do provider, ≈ US$ 0,0013 por chamada (233 × 2,50 + 1.408 × 0,25 + ~35 × 10, por milhão), de volta ao patamar de antes de 12/08.
- Encurtar o manual abaixo de ~4.050 caracteres (4.096 de prefixo menos os 44 fixos) zera o cache em silêncio. `app/tests/test_prompt.py` falha se o prefixo comum cair abaixo de 1.024 tokens.
- Qualquer coisa variável que alguém puser no system (nome da empresa, data, usuário) reabre o incidente. O teste `test_system_e_constante` pega.
- O cache do provider expira; a primeira chamada depois de um período parado paga cheio.

## Evidência

- Item: `inc04-prefixo-no-cache-do-provider` (reset do provider, duas perguntas que chegam ao modelo, `cached_tokens >= 1024` na mais recente). `FAIL` na baseline, `PASS` na `main`.
- Roteiro, passo 5, na `main`:

```
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

```
answer in 1641 cached 1408     <- segunda pergunta
answer in 1643 cached 0        <- primeira pergunta depois do reset
```

- Jaeger: span `chat gpt-fake-large` com `gen_ai.usage.input_tokens=1638` e `gen_ai.usage.cache_read.input_tokens=1408`. Em `development`, `gen_ai.input.messages` traz `Data e hora atual: 2026-12-08T07:56:52-03:00`.
- Gate com o `app/` da v1: `FAIL inc04-prefixo-no-cache-do-provider (INC-04)`, motivo `a segunda chamada answer teve cached_tokens = 0, mínimo 1024`.
- O PR de demonstração do CI desfaz esta decisão e o gate reprova por este item (links no README, seção "Gate e CI").
