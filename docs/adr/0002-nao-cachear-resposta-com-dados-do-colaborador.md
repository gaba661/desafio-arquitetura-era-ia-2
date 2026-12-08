# 0002. Não cachear resposta que usa dados do colaborador

- Status: aceita
- Data: 2026-12-08
- Nível: solução

## Contexto

- Incidente: [INC-02](../incidents/INC-02.md). O Carlos recebeu o saldo de férias da Ana.
- Na v1, a Ana pergunta "Quantos dias de férias eu tenho?" (18 dias, `origin: model`). O Carlos faz a mesma pergunta e recebe 18 dias com `origin: exact_cache`; o `hr-fake` diz 7. A Daniela recebe 12 dias; depois de um `PATCH` para 9, continua recebendo 12 do cache exato.
- Causa (`main.py` da v1): os caches eram consultados antes de saber se a pergunta era pessoal, e toda resposta era gravada, inclusive a que levou o bloco `[source: colaborador]` com os dados do `hr-fake`.
- Efeito duplo: outra pessoa recebe o dado de quem perguntou primeiro, e a própria pessoa recebe dado velho depois que o RH muda.
- `eu`, `meu`, `tenho` não contam no embedding do provider: "Quantos dias de férias tenho?" e "Quantos dias de férias eu tenho?" têm similaridade 1,0. Pular só a gravação não basta.
- No roteiro, passo 7, o avaliador refaz as perguntas pessoais em `development` e quer ver as mensagens no trace. Resposta pessoal vinda de cache não teria chamada nem mensagens.
- Aulas: "O cache hit precisa ser confiável" (05/02 02:34); resposta que depende de informação atualizada não reusa a antiga (05/03 02:16).

## Opções consideradas

1. Pergunta pessoal não lê nem grava nenhum dos dois caches. **Escolhida.**
2. Cache por colaborador com hash dos dados do `hr-fake` na chave. Atende, mas exige chamar o `hr-fake` antes do cache, guarda dado pessoal em repouso, acumula linhas a cada mudança de saldo e quebra o passo 7.
3. Cache por colaborador com TTL curto. Deixa uma janela de dado velho; o critério de aceite pede a mudança na próxima pergunta.
4. Cache por colaborador invalidado por evento do RH. O `hr-fake` não emite evento; seria mais um canal para manter.

## Decisão

- `personal = bool(x_employee_id) and hr.is_personal(question)`, decidido antes dos caches.
- Se `personal`: não consulta o cache exato nem o semântico (`app.cache.bypass=true` nos spans `cache.exact_lookup` e `cache.semantic_lookup`) e não grava (`app.cache.skip_reason=personal` no span `cache.store`). O `hr-fake` é consultado a cada pergunta pessoal (span `hr.get_employee`).
- O critério é o que entrou no contexto. A detecção continua a regex de `hr.py` (fora de escopo). Pergunta pessoal que a regex não pega não recebe o bloco do colaborador; a resposta vem só dos documentos e é reaproveitável.
- Conta do custo: com o prefixo estável (ADR 0004), uma chamada pessoal sai por ≈ US$ 0,0013 pela tabela do provider (233 tokens cheios × 2,50 + 1.408 em cache × 0,25 + ~35 de saída × 10, por milhão). O ganho de um cache por colaborador não paga a complexidade.

## Consequências

- Cada colaborador recebe o próprio dado, sempre atualizado.
- Toda pergunta pessoal paga uma chamada ao modelo e uma ao `hr-fake`.
- Nenhuma resposta com dado pessoal fica guardada no Postgres.
- Uma resposta de política nunca é servida a uma pergunta pessoal de embedding igual, e vice-versa.
- A regex de pergunta pessoal é grosseira; um falso negativo só custa uma resposta sem os dados do colaborador.

## Evidência

- Itens: `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-atualizado-no-hr`. `FAIL` na baseline, `PASS` na `main`.
- Roteiro, passo 3, na `main`:

```
ask tok-ana "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"
```

```
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
{"answer":"Saldo de férias disponível: 7 dias.","sources":[],"origin":"model"}
{"answer":"Saldo de férias disponível: 5 dias.","sources":[],"origin":"model"}
```

- Três chamadas `answer` novas em `curl -s "localhost:8090/admin/calls?last=10"`. No Jaeger, `app.personal=true`, `app.cache.bypass=true` e `app.cache.skip_reason=personal`.
- Gate com o `app/` da v1: `FAIL inc02-saldo-carlos-depois-da-ana (INC-02)`, motivo `a resposta não contém "7 dias" (resposta: "Saldo de férias disponível: 18 dias.")`.
