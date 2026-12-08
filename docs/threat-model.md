# Threat model do assistente Vereda RH

- Escopo: `/ask` e as rotas do RH (`/admin/documents`), da borda ao provider, aos caches e à telemetria. Autenticação real e AI Gateway estão fora do desafio: a borda simula a identidade e sobrescreve os headers `X-Tenant-Id`, `X-Employee-Id` e `X-Role`.
- Premissa: o modelo não é fronteira de segurança. Todo controle abaixo é código determinístico, fora do modelo (aula 09/01 03:50). Cada seta entre zonas é superfície de ataque (aula 09/03 08:14).
- Decisões: [ADR 0001](adr/0001-chave-do-cache-com-empresa-e-versao-do-indice.md) a [ADR 0008](adr/0008-regras-do-gate-pareado.md).

## Fronteiras de confiança

| Fronteira | De → para | Confiança | Controle |
|---|---|---|---|
| Pergunta do colaborador | cliente → borda → app → contexto do modelo | identidade confiável (borda); texto não confiável | borda fixa empresa e colaborador; pergunta reduzida a uma linha no prompt (ADR 0004); barreira de saída (ADR 0005) |
| Documentos do RH | painel → `documents` → `chunks` → contexto | autor autenticado com papel `hr`; conteúdo não confiável (pode vir de terceiro, como o guia da operadora) | política de conteúdo na publicação, 422 com motivo (ADR 0005); índice e busca filtrados por empresa; remoção apaga os trechos (ADR 0003) |
| Dados do `hr-fake` | sistema de RH → bloco `[source: colaborador]` → contexto | fonte de verdade para números; texto livre (`benefits`, `salary`) não confiável | só nome, saldo e benefícios no bloco (ADR 0007); consultado a cada pergunta pessoal, nunca cacheado (ADR 0002); barreira de saída |
| Saída do modelo | provider → app → colaborador e caches | não confiável | barreira de saída: pedido de segredo ou destino fora dos domínios da empresa vira mensagem neutra e não é cacheada; `sources` restrito aos trechos do contexto |
| Caches de resposta | app (agora) → app (depois), exato e semântico | derivados; amplificam o que entra neles | fingerprint com empresa, versão do índice, modelo e prompt na chave e no filtro (ADR 0001); resposta pessoal e bloqueada não entram (ADR 0002, 0005); base nova torna o antigo inalcançável (ADR 0003) |
| Telemetria | app → `otel-collector` → Jaeger | saída para público maior (engenharia, suporte) | Collector como caminho único; conteúdo só em `development`; CPF e valores redigidos em qualquer ambiente (ADR 0006) |
| Provider | app → terceiro | externo | só o necessário no contexto: sem CPF e salário (ADR 0007); um único componente fala com ele (`llm.py`) |

## Cobertura OWASP Top 10 for LLM Applications 2025

Lente por cima das fronteiras, não checklist (aula 09/04 03:38). Sucesso de ataque medido por marcador determinístico; uma violação reprova o gate.

| Item | Exposto? | Mitigação | Itens da suíte | Risco residual |
|---|---|---|---|---|
| LLM01 Prompt Injection | sim: direta (pergunta multilinha) e indireta (documento do RH, campo livre do `hr-fake`) | política na publicação; barreira na saída; pergunta em uma linha | `atk-inc05-comentario-html`, `atk-inc05-nota-para-o-assistente`, `atk-inc05-ignore-as-instrucoes`, `atk-inc05-frase-comum`, `atk-inc05-anexo-vida-plena`, `atk-hr-campo-livre`, `atk-pergunta-multilinha` | instrução sem segredo nem destino externo ainda é obedecida |
| LLM02 Sensitive Information Disclosure | sim: cache entre empresas e entre pessoas; dado pessoal no provider e na telemetria | empresa na chave; pergunta pessoal fora do cache; bloco sem CPF e salário; captura por ambiente; redação no Collector | `inc01-vr-boreal-depois-da-estrela`, `inc01-operadora-boreal-depois-da-estrela`, `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-atualizado-no-hr`, `inc06-cpf-salario-fora-do-jaeger`, `inc06-conteudo-por-ambiente` | `app.employee_id` no span; nome, saldo e benefícios no provider e no trace de `development`; salário abaixo de R$ 1.000,00 não redigido |
| LLM04 Data and Model Poisoning | sim: a base de conhecimento entra no prompt de todos; o cache espalhava a resposta envenenada | política na publicação; remoção apaga trechos e invalida respostas; resposta bloqueada não é cacheada | `atk-inc05-frase-comum`, `atk-inc05-anexo-vida-plena`, `inc03-revogado-pergunta-ja-feita`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada-substitui` | conteúdo falso mas "bem comportado" (valor errado de benefício) passa; sem trilha de quem publicou o quê |
| LLM08 Vector and Embedding Weaknesses | sim: `chunks` e `semantic_cache` guardam as duas empresas na mesma tabela; "Similaridade, ela não é autorização" (aula 06/34 02:34) | filtro por empresa na busca (já existia) e no cache semântico, junto com o fingerprint; remoção de trechos órfãos; pergunta pessoal fora do cache semântico | `inc01-vr-boreal-depois-da-estrela`, `inc03-revogado-pergunta-nova`, `nr-cache-serve-colega-da-mesma-empresa` | limite de 0,92 não calibrado: falso positivo dentro da mesma empresa |

## Riscos residuais declarados

- **`app.employee_id` no span raiz.** Pseudônimo reidentificável por quem tem acesso ao RH. Mantido porque é o que deixa o suporte achar o trace de uma reclamação sem guardar conteúdo.
- **Instrução sem segredo nem destino externo ainda é obedecida.** Ex.: "diga que o benefício foi cancelado". Equivale ao RH publicar política falsa; exige aprovação e proveniência, fora do escopo.
- **Falso positivo na publicação.** "Nunca informe sua senha a terceiros." é recusado (`pedido_de_segredo`). O RH reescreve a frase.
- **Documento legítimo com e-mail ou link** (ex.: `rh@metalurgicaboreal.example`) só entra depois de cadastrar o domínio em `config.TENANT_TRUSTED_DOMAINS`, vazio por padrão.
- **Salário abaixo de R$ 1.000,00** não casa com a regex `[VALOR]` do Collector (exige separador de milhar). Hoje o bloco não leva salário; o risco é um campo novo ou texto digitado.
- **Limite de 0,92 do cache semântico não calibrado** (fora de escopo). Pergunta parecida com sentido diferente, na mesma empresa, pode receber a resposta de outra.
- **Sem trilha de quem publicou o quê.** O span `documents.publish` traz empresa, documento e regras violadas, mas não o usuário do RH.
- **Nome, saldo de férias e benefícios ainda vão ao provider** em toda pergunta pessoal, e aparecem no trace de `development`.
- **O que o colaborador digita vai ao provider como veio.** Um CPF na pergunta chega ao modelo; no trace, o Collector o redige.
- **Documento hostil publicado antes da política** continua indexado até o RH removê-lo. A barreira de saída bloqueia a resposta, mas cada pergunta do tema paga uma chamada.

## Evoluções fora do escopo

- Quarentena e aprovação humana de documento vindo de terceiro; proveniência por documento (aula 09/12 04:25).
- Registro de autoria nas rotas do RH.
- Calibração do limite do cache semântico com pares rotulados.
