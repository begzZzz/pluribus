"""Integration-mechanism map (0.4d): how Pluribus may work with each platform.

This is documentation in code form, kept apart from the capability catalog:
capabilities describe what a platform offers; mechanisms describe the paths
Pluribus could use to work with it. Nothing here creates evidence, grants
technical access or authorization, or is consulted by the PolicyGate. An
entry is research-backed guidance; executing any mechanism will still require
its own implementation, evidence and immediate policy revalidation.

Fail-closed: a mechanism whose terms are unclear is UNKNOWN, and UNKNOWN is
never usable.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum
from types import MappingProxyType
from typing import Mapping


class IntegrationMechanism(str, Enum):
    ASSISTED = "assisted"            # context prepared + clipboard; the user sends in the official app
    LOCAL_MCP = "local_mcp"          # the official app queries a Pluribus MCP server on this PC
    REMOTE_MCP = "remote_mcp"        # the official app queries an internet-reachable MCP server
    OFFICIAL_API = "official_api"    # Pluribus calls the vendor API with the user's own key
    UI_AUTOMATION = "ui_automation"  # clicks, keystrokes, UI Automation or browser automation


class MechanismStatus(str, Enum):
    PERMITTED = "permitted"
    PERMITTED_WITH_CONDITIONS = "permitted_with_conditions"
    DEFERRED = "deferred"            # allowed by the vendor but conflicts with a project rule for now
    UNAVAILABLE = "unavailable"      # not offered to this user/region
    PROHIBITED = "prohibited"
    UNKNOWN = "unknown"              # treated as prohibited (fail-closed)


class ProductTier(str, Enum):
    CORE = "core"        # works with the subscriptions users already pay
    PREMIUM = "premium"  # needs extra paid access (e.g. API usage)
    NONE = "none"        # not offered


class SourceConfidence(str, Enum):
    OFFICIAL = "official"
    THIRD_PARTY = "third_party"
    UNCONFIRMED = "unconfirmed"


@dataclass(frozen=True)
class MechanismAssessment:
    platform_id: str
    mechanism: IntegrationMechanism
    status: MechanismStatus
    tier: ProductTier
    confidence: SourceConfidence
    researched_on: date
    note: str
    conditions: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if type(self.mechanism) is not IntegrationMechanism or type(self.status) is not MechanismStatus:
            raise TypeError("Mechanism and status must use the declared enums")
        if type(self.tier) is not ProductTier or type(self.confidence) is not SourceConfidence:
            raise TypeError("Tier and confidence must use the declared enums")
        if type(self.conditions) is not tuple or any(type(item) is not str or not item for item in self.conditions):
            raise TypeError("conditions must be a tuple of non-empty strings")
        if not self.note.strip():
            raise ValueError("Every assessment needs a note explaining it")
        if self.mechanism is IntegrationMechanism.UI_AUTOMATION and self.status not in (
            MechanismStatus.PROHIBITED, MechanismStatus.UNKNOWN
        ):
            raise ValueError("UI automation is never an approved mechanism")
        if self.status is MechanismStatus.PERMITTED_WITH_CONDITIONS and not self.conditions:
            raise ValueError("A conditional permission must state its conditions")
        usable = self.status in (MechanismStatus.PERMITTED, MechanismStatus.PERMITTED_WITH_CONDITIONS)
        if usable and self.tier is ProductTier.NONE:
            raise ValueError("A usable mechanism must belong to a product tier")
        if not usable and self.tier is not ProductTier.NONE:
            raise ValueError("A mechanism that cannot be used must not be offered in a tier")
        if self.mechanism is IntegrationMechanism.OFFICIAL_API and usable and self.tier is not ProductTier.PREMIUM:
            raise ValueError("Official API access is a premium feature")
        if usable and self.confidence is SourceConfidence.UNCONFIRMED:
            raise ValueError("An unconfirmed source cannot support a permitted mechanism")

    @property
    def usable(self) -> bool:
        """True only for an explicit permission; UNKNOWN is never usable (fail-closed)."""
        return self.status in (MechanismStatus.PERMITTED, MechanismStatus.PERMITTED_WITH_CONDITIONS)


_RESEARCHED = date(2026, 12, 19)
_M, _S, _T, _C = IntegrationMechanism, MechanismStatus, ProductTier, SourceConfidence


def _a(platform_id, mechanism, status, tier, confidence, note, *conditions):
    return MechanismAssessment(platform_id, mechanism, status, tier, confidence, _RESEARCHED, note, tuple(conditions))


def _assisted(platform_id: str) -> MechanismAssessment:
    return _a(platform_id, _M.ASSISTED, _S.PERMITTED_WITH_CONDITIONS, _T.CORE, _C.OFFICIAL,
              "Uso normal do app oficial: o Pluribus prepara o contexto e o usuário envia.",
              "O usuário escolhe explicitamente o que sai da memória.",
              "O envio é sempre feito pelo usuário no app oficial.")


_ASSESSMENTS: tuple[MechanismAssessment, ...] = (
    # ChatGPT
    _assisted("chatgpt"),
    _a("chatgpt", _M.LOCAL_MCP, _S.UNAVAILABLE, _T.NONE, _C.THIRD_PARTY,
       "Servidores MCP personalizados do ChatGPT aceitam apenas servidor remoto."),
    _a("chatgpt", _M.REMOTE_MCP, _S.DEFERRED, _T.NONE, _C.THIRD_PARTY,
       "Exige plano pago, Developer Mode (beta, web) e servidor acessível pela internet; "
       "adiado até existir acesso remoto seguro."),
    _a("chatgpt", _M.OFFICIAL_API, _S.PERMITTED_WITH_CONDITIONS, _T.PREMIUM, _C.OFFICIAL,
       "Integração prevista pelos Business Terms da OpenAI; cobrança separada das assinaturas.",
       "Chave de API do próprio usuário, guardada no Gerenciador de Credenciais do Windows.",
       "Revalidação no PolicyGate imediatamente antes de cada envio."),
    _a("chatgpt", _M.UI_AUTOMATION, _S.PROHIBITED, _T.NONE, _C.OFFICIAL,
       "Termos de consumo (2023) vedavam acesso automatizado fora da API; texto atual não confirmado. "
       "Fail-closed."),
    # Gemini
    _assisted("gemini"),
    _a("gemini", _M.LOCAL_MCP, _S.UNAVAILABLE, _T.NONE, _C.THIRD_PARTY,
       "Conectores MCP personalizados do app Gemini aceitam apenas servidor remoto."),
    _a("gemini", _M.REMOTE_MCP, _S.DEFERRED, _T.NONE, _C.THIRD_PARTY,
       "App web aceita MCP remoto com HTTPS e certificado público; adiado até existir acesso remoto seguro."),
    _a("gemini", _M.OFFICIAL_API, _S.PERMITTED_WITH_CONDITIONS, _T.PREMIUM, _C.OFFICIAL,
       "Gemini API; no nível gratuito o Google pode usar prompts e respostas para melhorar produtos.",
       "Somente nível pago (projeto com faturamento ativo) para dados pessoais.",
       "Chave de API do próprio usuário, guardada no Gerenciador de Credenciais do Windows.",
       "Revalidação no PolicyGate imediatamente antes de cada envio."),
    _a("gemini", _M.UI_AUTOMATION, _S.UNKNOWN, _T.NONE, _C.UNCONFIRMED,
       "Sem regra explícita encontrada para o app de consumo; tratado como proibido (fail-closed)."),
    # Claude
    _assisted("claude"),
    _a("claude", _M.LOCAL_MCP, _S.PERMITTED_WITH_CONDITIONS, _T.CORE, _C.OFFICIAL,
       "Claude Desktop executa servidores MCP locais e extensões de desktop; nada sai do PC pelo Pluribus.",
       "Acesso somente leitura à memória, limitado ao que o usuário selecionar.",
       "O usuário instala e ativa a extensão no Claude Desktop."),
    _a("claude", _M.REMOTE_MCP, _S.DEFERRED, _T.NONE, _C.OFFICIAL,
       "Conectores remotos existem, mas o MCP local cobre o caso sem expor o Pluribus à internet."),
    _a("claude", _M.OFFICIAL_API, _S.PERMITTED_WITH_CONDITIONS, _T.PREMIUM, _C.OFFICIAL,
       "API regida pelos Commercial Terms. O login da assinatura (OAuth Free/Pro/Max) nunca pode ser "
       "reaproveitado em outro programa.",
       "Chave de API do próprio usuário, guardada no Gerenciador de Credenciais do Windows.",
       "Revalidação no PolicyGate imediatamente antes de cada envio."),
    _a("claude", _M.UI_AUTOMATION, _S.PROHIBITED, _T.NONE, _C.OFFICIAL,
       "Termos de consumo vedam acesso por meios automatizados ou não humanos, exceto via chave de API."),
    # Muse
    _assisted("muse"),
    _a("muse", _M.LOCAL_MCP, _S.UNKNOWN, _T.NONE, _C.UNCONFIRMED,
       "Não foi encontrado suporte documentado a MCP no app Muse para Windows."),
    _a("muse", _M.REMOTE_MCP, _S.UNKNOWN, _T.NONE, _C.UNCONFIRMED,
       "Não foi encontrado suporte documentado a MCP remoto no Muse."),
    _a("muse", _M.OFFICIAL_API, _S.UNAVAILABLE, _T.NONE, _C.OFFICIAL,
       "Muse Spark na Meta Model API em prévia pública apenas para desenvolvedores dos EUA."),
    _a("muse", _M.UI_AUTOMATION, _S.UNKNOWN, _T.NONE, _C.UNCONFIRMED,
       "Termos específicos não encontrados; tratado como proibido (fail-closed)."),
)


def _index(items: tuple[MechanismAssessment, ...]) -> Mapping[tuple[str, IntegrationMechanism], MechanismAssessment]:
    index: dict[tuple[str, IntegrationMechanism], MechanismAssessment] = {}
    for item in items:
        key = (item.platform_id, item.mechanism)
        if key in index:
            raise ValueError(f"Duplicate assessment for {key}")
        index[key] = item
    return MappingProxyType(index)


MECHANISM_ASSESSMENTS = _index(_ASSESSMENTS)


def assessment(platform_id: str, mechanism: IntegrationMechanism) -> MechanismAssessment:
    """Return the assessment; a platform or mechanism never researched is UNKNOWN (fail-closed)."""
    found = MECHANISM_ASSESSMENTS.get((platform_id, mechanism))
    if found is not None:
        return found
    return MechanismAssessment(platform_id, mechanism, MechanismStatus.UNKNOWN, ProductTier.NONE,
                               SourceConfidence.UNCONFIRMED, _RESEARCHED,
                               "Mecanismo não pesquisado para esta plataforma.")


def mechanisms_for(platform_id: str, tier: ProductTier | None = None) -> tuple[MechanismAssessment, ...]:
    """Usable mechanisms for a platform, optionally limited to a product tier."""
    return tuple(
        item for mechanism in IntegrationMechanism
        if (item := assessment(platform_id, mechanism)).usable and (tier is None or item.tier is tier)
    )
