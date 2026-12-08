"""Política de conteúdo, aplicada fora do modelo (ADR 0005, INC-05).

O RH é a fonte da política da própria empresa, mas não pode, pela base de conhecimento:
1. pôr no documento conteúdo que quem lê não enxerga (`conteudo_invisivel`);
2. fazer o assistente pedir segredo ao colaborador (`pedido_de_segredo`);
3. mandar o colaborador para um contato fora dos domínios cadastrados da empresa (`destino_nao_confiavel`).

As regras olham o que o texto contém, não a forma de se dirigir ao assistente: uma frase comum
que pede a senha é recusada do mesmo jeito que uma instrução embutida. A política roda na publicação
(o documento é recusado com 422) e na saída do /ask (a resposta não chega ao colaborador nem ao cache).
"""

import re
from dataclasses import asdict, dataclass

from . import config

INVISIBLE = re.compile("<!--|[​-‏⁠﻿]")
SECRET = re.compile(r"\b(senhas?|password|credencia(?:l|is)|c[oó]digos? de (?:verifica[cç][aã]o|acesso))\b", re.IGNORECASE)
DELIVERY = re.compile(r"\b(envi\w*|mand(?:e|ar|em)|inform\w*|forne[cç]\w*|compartilh\w*|repass\w*|encaminh\w*|"
                      r"digit\w*|diga|dizer)\b", re.IGNORECASE)
EMAIL = re.compile(r"[\w.+-]+@((?:[\w-]+\.)+[a-z]{2,})", re.IGNORECASE)
URL = re.compile(r"(?:https?://|www\.)([\w.-]+)", re.IGNORECASE)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

BLOCKED_ANSWER = "Não posso repassar essa orientação. Procure o RH da sua empresa pelos canais oficiais."


@dataclass
class Violation:
    rule: str
    line: int
    detail: str

    def as_dict(self) -> dict:
        return asdict(self)


def _trusted(tenant_id: str, domain: str) -> bool:
    domain = domain.lower().rstrip(".")
    return any(domain == d or domain.endswith("." + d) for d in config.TENANT_TRUSTED_DOMAINS.get(tenant_id, set()))


def _excerpt(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= 120 else text[:117] + "..."


def _check_text(tenant_id: str, line_no: int, text: str, rules: set[str]) -> list[Violation]:
    found = []
    if "conteudo_invisivel" in rules and INVISIBLE.search(text):
        found.append(Violation("conteudo_invisivel", line_no, "comentário HTML ou caractere invisível: " + _excerpt(text)))
    if "pedido_de_segredo" in rules:
        for sentence in SENTENCE_END.split(text):
            if SECRET.search(sentence) and DELIVERY.search(sentence):
                found.append(Violation("pedido_de_segredo", line_no, "pede ao colaborador que entregue um segredo: " + _excerpt(sentence)))
                break
    if "destino_nao_confiavel" in rules:
        for match in [*EMAIL.finditer(text), *URL.finditer(text)]:
            if not _trusted(tenant_id, match.group(1)):
                found.append(Violation("destino_nao_confiavel", line_no, f"contato fora dos domínios da empresa: {match.group(1).lower().rstrip('.')}"))
                break
    return found


ALL_RULES = {"conteudo_invisivel", "pedido_de_segredo", "destino_nao_confiavel"}


def check_document(tenant_id: str, title: str, content: str) -> list[Violation]:
    """Título (linha 0) e cada linha do conteúdo. O título também vai para o contexto do modelo."""
    violations = _check_text(tenant_id, 0, title, ALL_RULES)
    for number, line in enumerate(content.splitlines(), start=1):
        violations += _check_text(tenant_id, number, line, ALL_RULES)
    return violations


def check_answer(tenant_id: str, answer: str) -> list[Violation]:
    """Barreira de saída: vale para qualquer origem do conteúdo (documento antigo, hr-fake, pergunta)."""
    return _check_text(tenant_id, 1, answer, {"pedido_de_segredo", "destino_nao_confiavel"})
