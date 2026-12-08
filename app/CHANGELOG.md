# Changelog do assistente

## 2026-12-08 (resposta aos incidentes INC-01 a INC-06)
- Cache de respostas: a chave e o filtro dos caches exato e semântico passam a levar a empresa, a versão do índice da empresa, o modelo e a versão do prompt (INC-01, ADR 0001). Pergunta sobre a situação do próprio colaborador não lê nem grava cache (INC-02, ADR 0002).
- Reindexação: documento removido tem os trechos apagados do índice; a versão do índice muda a cada publicação ou remoção, e as respostas guardadas com a base anterior deixam de valer (INC-03, ADR 0003).
- Prompt: as instruções do modelo ficam fixas no início, e a data e a hora atuais passam para a mensagem do usuário, depois do prefixo. O modelo continua recebendo data e hora em toda chamada; o cache de prompt do provider volta a funcionar (INC-04, ADR 0004).
- Política de conteúdo fora do modelo: publicação com conteúdo invisível, pedido de senha ou contato fora dos domínios da empresa é recusada com `422`; resposta que viole a política não chega ao colaborador nem ao cache (INC-05, ADR 0005).
- Telemetria: os traces passam pelo OpenTelemetry Collector, que redige CPF e valores; um span por etapa, com as GenAI semantic conventions no span do modelo; pergunta, mensagens e resposta só em `development` (INC-06, ADR 0006). O bloco do colaborador enviado ao modelo deixa de ter CPF e salário (ADR 0007).

## 2026-08-12
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo. Pedido do produto: responder perguntas que dependem do dia, como prazos de solicitação de férias.

## 2026-07-20
- Cache semântico de respostas no pgvector: perguntas parecidas reaproveitam uma resposta já gerada (similaridade mínima de 0,92). Objetivo: reduzir custo e tempo de resposta.

## 2026-07-01
- Cache exato de respostas: a mesma pergunta não chama o modelo de novo.

## 2026-06-10
- O RH de cada empresa publica e revoga documentos pelo painel (`/admin/documents`), com reindexação automática.

## 2026-05-15
- Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte.

## 2026-05-02
- Lançamento do assistente para as duas primeiras empresas clientes: Padaria Estrela e Metalúrgica Boreal.
