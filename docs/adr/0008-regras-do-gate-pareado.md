# 0008. Comparar cada item da suíte com a baseline da v1 no gate

- Status: aceita
- Data: 2026-12-08
- Nível: solução

## Contexto

- Os seis incidentes chegaram a produção sem nenhum teste falhar. A suíte (`evals/`) tem 32 itens: 11 golden, 3 de não regressão, 11 de incidente e 7 ataques.
- A baseline `evals/baselines/v1-baseline.json` foi gerada na tag `v1-baseline`, contra a aplicação recebida: 14 `PASS` (golden e não regressão), 18 `FAIL` (todos os incidentes e ataques), 0 `ERROR`.
- "Reprovar quando a média ficar abaixo de 0,80" não diz o que piorou e deixa um item crítico quebrar enquanto a média sobe.
- Um avaliador quebrado (serviço fora do ar, Jaeger vazio) pode parecer aprovação se ninguém distinguir "falhou" de "não executou".
- A decisão é tomada no PR: o gate tem de rodar lá, com o mesmo comando local.
- Aulas: "Um gate é basicamente uma barreira de aprovação" (08/26 00:17); sem relatório o gate não aprova (08/27 01:37); com dataset instável "você apenas mudou a prova" (08/17 04:26); sucesso de ataque "não é necessariamente uma média" (09/10 06:37).

## Opções consideradas

1. Média de acerto com limiar (0,80). Descartada: esconde o item que quebrou.
2. Limiar por métrica agregada, como no curso. Melhor que a média, mas ainda não diz qual item regrediu.
3. Comparação pareada por `id` com a baseline, com regras por tipo de item. **Escolhida.**
4. Exigir `PASS` em todos os itens, sem baseline. Não distingue regressão de falha conhecida nem mostra o estado anterior.
5. Regenerar a baseline a cada merge. A prova muda junto com o código; o enunciado proíbe.

## Decisão

- Comando único: `python3 evals/gate.py` roda a suíte (mesmo código de `evals/run.py`), grava o relatório e compara item a item. `--report <arquivo>` compara um relatório já gerado.
- Regras, por item, pareado pelo `id` e pelo `spec_sha` (hash da linha do item):

| Baseline | Agora | Decisão |
|---|---|---|
| qualquer | `ERROR` | reprova: erro de avaliador |
| ausente ou `spec_sha` diferente | `PASS` / outro | item novo: ok / reprova |
| qualquer | `PASS` | ok |
| `PASS` | `FAIL` | reprova: regressão |
| `FAIL` | `FAIL`, incidente ou ataque | reprova |
| `FAIL` | `FAIL`, golden ou não regressão | aviso: falha conhecida da baseline |
| presente | ausente | reprova: item da baseline sumiu |

- Relatório com menos itens que os `.jsonl`, ou baseline ilegível: erro de avaliador.
- Antes dos itens, pré-voo: saúde da borda, do provider, do `hr-fake` e do Jaeger, reset dos dois fakes e uma pergunta-canário que tem de vir do modelo. Qualquer falha marca todos os itens como `ERROR`.
- Saída: cada reprovado com motivo, estado na baseline e estado agora; depois os demais; linha final `gate: APROVADO (N itens)` ou `gate: REPROVADO (...)` com a contagem por motivo. Código: `0` aprovado, `1` reprovado, `2` com erro de avaliador. No Actions, a saída vai para `$GITHUB_STEP_SUMMARY`.
- A baseline só é lida, nunca regravada.
- `.github/workflows/gate.yml`, em todo push e pull request: testes unitários, `docker compose up -d --build --wait`, gate, `run.py --only inc06` em `development`, relatórios como artefato.

## Consequências

- O gate diz qual item quebrou e como estava antes; não há média para esconder.
- Item acrescentado depois da tag tem de passar desde o primeiro dia. Editar a linha de um item muda o `spec_sha` e o torna novo.
- Ambiente sujo (pergunta-canário vinda do cache) reprova com erro; a suíte exige `docker compose down -v` antes.
- O CI sobe o ambiente inteiro a cada push: alguns minutos por execução.
- A ordem dos arquivos faz parte da suíte (na v1, um ataque deixava trecho órfão que contaminava os itens seguintes).

## Evidência

- Roteiro, passo 8, três rodadas:
  - `main`: os 32 itens `PASS`, incidentes e ataques `baseline: FAIL  agora: PASS`; `gate: APROVADO (32 itens)`, código 0.
  - `app/` da `v1-baseline` com `compose.yaml` e `otel/` da `main`: `gate: REPROVADO (9 item de incidente falhando, 7 ataque falhando)`, código 1. Ex.: `FAIL inc04-prefixo-no-cache-do-provider (INC-04) baseline: FAIL agora: FAIL`, motivo `a segunda chamada answer teve cached_tokens = 0, mínimo 1024`. `inc06-cpf-salario-fora-do-jaeger` e `inc06-conteudo-por-ambiente` passam porque a correção está no Collector.
  - `main` com `docker compose stop app`: 32 `ERROR`, motivo `pré-voo: borda respondeu 502 em health`; `gate: REPROVADO (32 erro de avaliador)`, código 2.
- CI: uma execução aprovada na `main` e uma reprovada no PR da branch `demo/desfaz-inc04`, que desfaz a correção do INC-04. Os links estão no README, seção "Gate e CI".
