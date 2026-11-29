"""Ajuda: central de artigos e a vity.IA, o chatbot de suporte do canto da tela."""

from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from .ai import feature_enabled
from .models import AIUsageLog
from .support import artigos_para, buscar_artigos, responder
from .templatetags.ai_format import ai_markdown

SESSAO_HISTORICO = "suporte_historico"
MAX_PERGUNTA = 1000
MAX_TURNOS = 6
LIMITE_PERGUNTAS = 30  # por usuário a cada 10 minutos
JANELA_LIMITE = 600


def _artigo_json(artigo):
    return {"id": artigo.id, "titulo": artigo.titulo, "texto": artigo.texto, "url": artigo.url()}


@login_required
def central(request):
    busca = (request.GET.get("q") or "").strip()[:200]
    artigos = buscar_artigos(busca, request.user, limite=50) if busca else artigos_para(request.user)
    return render(
        request,
        "core/ajuda.html",
        {
            "page_title": "Ajuda",
            "active_module": "ajuda",
            "artigos": artigos,
            "busca": busca,
            "ia_ligada": feature_enabled(AIUsageLog.Feature.SUPPORT),
        },
    )


@login_required
@require_POST
def perguntar(request):
    pergunta = (request.POST.get("pergunta") or "").strip()
    if not pergunta:
        return JsonResponse({"erro": "Escreva sua dúvida."}, status=400)
    pergunta = pergunta[:MAX_PERGUNTA]
    chave = f"suporte-limite:{request.user.pk}"
    usadas = cache.get(chave, 0)
    if usadas >= LIMITE_PERGUNTAS:
        return JsonResponse(
            {"erro": "Muitas perguntas em pouco tempo. Aguarde alguns minutos e tente de novo."}, status=429
        )
    cache.set(chave, usadas + 1, JANELA_LIMITE)

    historico = request.session.get(SESSAO_HISTORICO, [])
    resultado = responder(
        pergunta,
        request.user,
        pagina=(request.POST.get("pagina") or "")[:120],
        historico=[{"role": t["role"], "content": t["content"]} for t in historico],
    )
    if resultado["origem"] == "ia":
        historico = (
            historico
            + [{"role": "user", "content": pergunta}, {"role": "assistant", "content": resultado["resposta"]}]
        )[-MAX_TURNOS * 2 :]
        request.session[SESSAO_HISTORICO] = historico
    return JsonResponse(
        {
            "resposta_html": str(ai_markdown(resultado["resposta"])),
            "artigos": [_artigo_json(a) for a in resultado["artigos"]],
            "origem": resultado["origem"],
        }
    )


@login_required
@require_POST
def limpar(request):
    request.session.pop(SESSAO_HISTORICO, None)
    return JsonResponse({"ok": True})
