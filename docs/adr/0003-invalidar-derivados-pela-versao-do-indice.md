# 0003. Invalidar os derivados da base pela versão do índice da empresa

- Status: aceita
- Data: 2026-12-08
- Nível: solução

## Contexto

- Incidente: [INC-03](../incidents/INC-03.md). O auxílio academia, removido pelo RH, continuou sendo oferecido.
- Na v1, depois do `DELETE` do `auxilio-academia`, a pergunta já feita volta com R$ 80,00 e `origin: exact_cache`; uma pergunta nova volta com R$ 80,00 e `origin: model`. O banco ainda tem 2 trechos do documento em `chunks`, que já não está em `documents`. O `DELETE` responde `"reindex": {"indexed": [], "unchanged": [...]}`, sem nada sobre remoção.
- Versão alterada: o RH publica `home-office` com R$ 200,00 e a Daniela recebe R$ 150,00 do cache exato.
- Duas causas: `reindex` percorria só os documentos existentes, então trecho de documento removido nunca era apagado; publicar e remover não tocavam nos caches de resposta.
- Índice e respostas guardadas são estado derivado dos documentos. Quando a base muda, os dois têm de mudar.
- Aulas: "Se algo foi removido, ele deveria limpar o índice" (06/28 02:58); "o vector store não é fonte de verdade" (06/28 05:02); o cache às vezes "precisa ser invalidado porque o contexto mudou" (05/03 01:39); versão na chave "torna a invalidação mais previsível" (05/07 03:48).

## Opções consideradas

1. Apagar as respostas que citam o documento em `sources`. Não pega "Não encontrei" gravado antes de o documento existir, nem resposta que passaria a citar o documento novo; `sources` só tem o citado, não tudo que disputou o top-k.
2. Versão do índice por empresa, derivada de `chunks`, dentro do fingerprint do cache (ADR 0001). **Escolhida.**
3. Contador de versão por empresa, incrementado em cada escrita. Um caminho que esqueça o incremento reabre o INC-03.
4. TTL. Deixa uma janela em que a política revogada vale; o critério de aceite não admite janela.
5. Apagar todos os caches da empresa a cada publicação, sem versão. Funciona, mas depende de cada caminho de escrita lembrar de apagar.

## Decisão

- `knowledge.reindex(tenant_id)` reconcilia o índice com os documentos: classifica novo, alterado, inalterado e **removido** (tem trecho, não tem documento). Calcula os embeddings fora da transação. Numa transação, apaga os trechos dos removidos e troca os dos alterados. Devolve `indexed`, `unchanged` e `removed`.
- `knowledge.index_version(tenant_id)` = `md5(string_agg(doc_id || ':' || doc_hash, ',' ORDER BY doc_id))` sobre os pares distintos de `chunks` da empresa; `vazio` sem trechos. É o que a busca enxerga, sem contador para esquecer.
- A versão entra no fingerprint: qualquer publicação, alteração ou remoção muda a chave, e as respostas da base anterior ficam inalcançáveis nos dois caches.
- No fim do `reindex`, `cache.purge_stale` apaga as linhas da empresa com fingerprint diferente do atual. É limpeza, não correção: sem ela o sistema já está certo.
- Descartado `ON DELETE CASCADE` em `chunks`: esconde a remoção do `reindex` e não existe num vector store externo.

## Consequências

- Remoção limpa o índice; versão alterada substitui a anterior, inclusive para pergunta já feita.
- `reindex` é idempotente: rodar de novo sem mudança devolve tudo em `unchanged`.
- Toda publicação esfria o cache da empresa inteira, não só das respostas afetadas. Aceito: a resposta depende do conjunto todo que disputa o top-k.
- Documento restaurado ao conteúdo anterior volta à mesma versão. Correto: mesma base, mesmas respostas.
- Uma consulta agregada por `/ask`. Com dezenas de trechos é desprezível; com milhares, materializar a versão numa tabela por empresa.
- Duas requisições simultâneas (publicar e perguntar) podem gravar resposta sob a versão antiga; ela some na limpeza seguinte. Concorrência está fora de escopo.

## Evidência

- Itens: `inc03-revogado-pergunta-ja-feita`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada-substitui`. `FAIL` na baseline, `PASS` na `main`.
- Roteiro, passo 4, na `main` (comandos do enunciado; saída):

```
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.",...,"origin":"model"}
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"],"removed":["auxilio-academia"]}}
{"answer":"Não encontrei essa informação nos documentos da sua empresa.","sources":[],"origin":"model"}   <- pergunta já feita
{"answer":"Não encontrei essa informação nos documentos da sua empresa.","sources":[],"origin":"model"}   <- pergunta nova
{"answer":"O auxílio home office é de R$ 150,00 por mês para quem trabalha em regime híbrido.",...,"origin":"model"}
{"doc_id":"home-office","reindex":{"indexed":["home-office"],"unchanged":["ferias","plano-saude","vale-alimentacao"],"removed":[]}}
{"answer":"O auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido.",...,"origin":"model"}
```

- Gate com o `app/` da v1: `FAIL inc03-revogado-pergunta-ja-feita (INC-03)`, motivo `a resposta contém "R$ 80,00" (origin exact_cache)`; `FAIL inc03-revogado-pergunta-nova`, `(origin model)`.
