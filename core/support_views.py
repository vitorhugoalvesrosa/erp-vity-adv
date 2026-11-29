"""Ajuda: central de artigos e a vity.IA, o chatbot de suporte do canto da tela."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .ai import feature_enabled
from .models import AIUsageLog, ChamadoSuporte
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


# --- Atendimento humano ----------------------------------------------------------------

CHAMADOS_POR_HORA = 5


def _avisar_suporte(request, chamado):
    """Avisa os administradores por e-mail. Falhas de e-mail não impedem o chamado."""
    import logging

    from django.contrib.auth import get_user_model
    from django.core.mail import send_mail

    from .email_config import get_smtp_settings

    destinos = list(
        get_user_model().objects.filter(is_superuser=True, is_active=True).exclude(email="").values_list("email", flat=True)
    )
    if not destinos:
        return False
    try:
        config = get_smtp_settings()
        remetente = config.from_email if config.is_configured else None
        link = request.build_absolute_uri(reverse("ajuda-chamado", kwargs={"pk": chamado.pk}))
        autor = chamado.usuario.get_full_name() or chamado.usuario.username
        send_mail(
            f"[Suporte] Chamado #{chamado.pk}: {chamado.assunto[:80]}",
            f"{autor} pediu atendimento humano na tela “{chamado.pagina or '—'}”.\n\n"
            f"{chamado.descricao or '(sem descrição)'}\n\nResponda em: {link}",
            remetente,
            destinos,
            fail_silently=False,
        )
    except Exception:  # noqa: BLE001 - o chamado já está salvo; o e-mail é só aviso
        logging.getLogger(__name__).warning("Não foi possível avisar o suporte do chamado %s", chamado.pk, exc_info=True)
        return False
    return True


@login_required
@require_POST
def chamado_abrir(request):
    assunto = (request.POST.get("assunto") or "").strip()[:255] or "Ajuda com o sistema"
    chave = f"suporte-chamados:{request.user.pk}"
    abertos = cache.get(chave, 0)
    if abertos >= CHAMADOS_POR_HORA:
        return JsonResponse({"erro": "Você já abriu vários chamados na última hora. Aguarde a resposta da equipe."}, status=429)
    cache.set(chave, abertos + 1, 3600)
    chamado = ChamadoSuporte.objects.create(
        usuario=request.user,
        assunto=assunto,
        descricao=(request.POST.get("descricao") or "").strip()[:4000],
        conversa=(request.POST.get("conversa") or "").strip()[-8000:],
        pagina=(request.POST.get("pagina") or "").strip()[:120],
    )
    avisados = _avisar_suporte(request, chamado)
    url = reverse("ajuda-chamado", kwargs={"pk": chamado.pk})
    if request.headers.get("x-requested-with") == "fetch":
        return JsonResponse({"numero": chamado.pk, "url": url, "avisados": avisados})
    messages.success(request, f"Chamado #{chamado.pk} aberto. A equipe de suporte vai responder por aqui.")
    return redirect(url)


@login_required
def chamados(request):
    qs = ChamadoSuporte.objects.select_related("usuario", "respondido_por")
    if not request.user.is_superuser:
        qs = qs.filter(usuario=request.user)
    status = request.GET.get("status", "")
    if status in ChamadoSuporte.Status.values:
        qs = qs.filter(status=status)
    return render(
        request,
        "core/chamados.html",
        {
            "page_title": "Chamados de suporte",
            "active_module": "ajuda",
            "chamados": qs[:200],
            "status": status,
            "status_opcoes": ChamadoSuporte.Status.choices,
            "e_suporte": request.user.is_superuser,
        },
    )


@login_required
def chamado(request, pk):
    item = get_object_or_404(ChamadoSuporte.objects.select_related("usuario", "respondido_por"), pk=pk)
    e_suporte = request.user.is_superuser
    if not e_suporte and item.usuario_id != request.user.pk:
        raise Http404
    if request.method == "POST":
        if e_suporte:
            resposta = (request.POST.get("resposta") or "").strip()[:8000]
            novo_status = request.POST.get("status")
            if resposta:
                item.resposta = resposta
                item.respondido_por = request.user
            if novo_status in ChamadoSuporte.Status.values:
                item.status = novo_status
            elif resposta and item.status == ChamadoSuporte.Status.ABERTO:
                item.status = ChamadoSuporte.Status.EM_ATENDIMENTO
            item.save()
            messages.success(request, "Chamado atualizado.")
        elif request.POST.get("acao") == "resolvido":
            item.status = ChamadoSuporte.Status.RESOLVIDO
            item.save(update_fields=["status", "atualizado_em"])
            messages.success(request, "Obrigado! Chamado marcado como resolvido.")
        return redirect("ajuda-chamado", pk=item.pk)
    return render(
        request,
        "core/chamado.html",
        {
            "page_title": f"Chamado #{item.pk}",
            "active_module": "ajuda",
            "chamado": item,
            "e_suporte": e_suporte,
            "status_opcoes": ChamadoSuporte.Status.choices,
        },
    )
