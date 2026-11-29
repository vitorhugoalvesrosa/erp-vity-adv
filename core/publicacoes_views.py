"""Publicações: fila de não tratadas, tratadas e descartadas, no estilo de triagem do Astrea."""

from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from juridico.models import Prazo, Publicacao, somar_dias_uteis

ABAS = (
    ("pendentes", "Não tratadas"),
    ("tratadas", "Tratadas"),
    ("descartadas", "Descartadas"),
    ("todas", "Todas"),
)
ACOES = {
    "concluir": "concluída{s} e marcada{s} como tratada{s}",
    "descartar": "descartada{s}",
    "reabrir": "de volta à fila de não tratadas",
}
BUSCA = (
    "titulo", "conteudo", "monitoramento", "tribunal", "orgao", "numero_processo",
    "processo__numero_cnj", "processo__titulo", "processo__cliente__nome",
)


def _require(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


def destino_seguro(request, padrao):
    destino = request.POST.get("next") or request.GET.get("next") or ""
    if destino and url_has_allowed_host_and_scheme(destino, {request.get_host()}, request.is_secure()):
        return destino
    return padrao


def _data(texto):
    try:
        return date.fromisoformat(texto)
    except (TypeError, ValueError):
        return None


def kpis():
    hoje = timezone.localdate()
    pendentes = Publicacao.objects.filter(processada=False, descartada=False)
    return {
        "nao_tratadas_hoje": pendentes.filter(publicada_em=hoje).count(),
        "nao_tratadas": pendentes.count(),
        "urgentes": pendentes.filter(Q(urgente=True) | Q(urgente_ia=True)).count(),
        "tratadas_hoje": Publicacao.objects.filter(processada=True, tratada_em__date=hoje).count(),
        "descartadas_hoje": Publicacao.objects.filter(descartada=True, tratada_em__date=hoje).count(),
    }


def criar_prazo(publicacao, dias, responsavel):
    """Prazo em dias úteis contados do dia seguinte à publicação (sem feriados: confira)."""
    vencimento = somar_dias_uteis(publicacao.publicada_em, dias)
    titulo = publicacao.providencia_ia or f"Prazo de {dias} dias — {publicacao.tipo_comunicacao or publicacao.titulo}"
    observacoes = (
        f"Criado a partir da publicação de {publicacao.publicada_em:%d/%m/%Y} ({publicacao.tribunal}"
        f"{' · ' + publicacao.orgao if publicacao.orgao else ''}). "
        f"{dias} dias úteis contados do dia seguinte à publicação, sem considerar feriados e suspensões: confira."
    )
    if publicacao.prazo_ia_fundamento:
        observacoes += f"\nFundamento sugerido: {publicacao.prazo_ia_fundamento}"
    return Prazo.objects.create(
        processo=publicacao.processo,
        publicacao=publicacao,
        titulo=titulo[:255],
        responsavel=publicacao.processo.responsavel if publicacao.processo.responsavel_id else responsavel,
        data_vencimento=vencimento,
        observacoes=observacoes,
    )


@login_required
def lista(request):
    _require(request, "juridico.view_publicacao")
    aba = request.GET.get("status") or "pendentes"
    if aba not in dict(ABAS):
        aba = "pendentes"
    queryset = Publicacao.objects.select_related("processo", "processo__cliente", "processo__responsavel").annotate(
        total_prazos=Count("prazos")
    )
    if aba == "pendentes":
        queryset = queryset.filter(processada=False, descartada=False)
    elif aba == "tratadas":
        queryset = queryset.filter(processada=True)
    elif aba == "descartadas":
        queryset = queryset.filter(descartada=True)

    busca = request.GET.get("q", "").strip()
    if busca:
        filtro = Q()
        for campo in BUSCA:
            filtro |= Q(**{f"{campo}__icontains": busca})
        queryset = queryset.filter(filtro)
    tribunal = request.GET.get("tribunal", "").strip()
    if tribunal:
        queryset = queryset.filter(tribunal=tribunal)
    de, ate = _data(request.GET.get("de")), _data(request.GET.get("ate"))
    if de:
        queryset = queryset.filter(publicada_em__gte=de)
    if ate:
        queryset = queryset.filter(publicada_em__lte=ate)
    if request.GET.get("urgentes") == "1":
        queryset = queryset.filter(Q(urgente=True) | Q(urgente_ia=True))

    # Não tratadas: as mais antigas primeiro (são as que vencem antes). Nas demais, as recentes primeiro.
    ordem = request.GET.get("ordem") or ("antigas" if aba == "pendentes" else "recentes")
    if ordem == "antigas":
        queryset = queryset.order_by("publicada_em", "capturada_em", "pk")
    else:
        queryset = queryset.order_by("-publicada_em", "-capturada_em", "-pk")

    page_obj = Paginator(queryset, 25).get_page(request.GET.get("page"))
    hoje = timezone.localdate()
    grupos = []
    for publicacao in page_obj.object_list:
        if not grupos or grupos[-1]["data"] != publicacao.publicada_em:
            grupos.append({"data": publicacao.publicada_em, "itens": []})
        grupos[-1]["itens"].append(publicacao)

    filtros = request.GET.copy()
    filtros.pop("page", None)
    filtros_sem_aba = filtros.copy()
    filtros_sem_aba.pop("status", None)
    return render(
        request,
        "core/publicacoes.html",
        {
            "page_title": "Publicações",
            "active_module": "publicacoes",
            "publication_kpis": kpis(),
            "status_filter": aba,
            "abas": ABAS,
            "grupos": grupos,
            "page_obj": page_obj,
            "search": busca,
            "tribunal": tribunal,
            "tribunais": Publicacao.objects.exclude(tribunal="").order_by("tribunal").values_list("tribunal", flat=True).distinct(),
            "de": request.GET.get("de", ""),
            "ate": request.GET.get("ate", ""),
            "ordem": ordem,
            "urgentes": request.GET.get("urgentes") == "1",
            "query_string": filtros.urlencode(),
            "query_sem_aba": filtros_sem_aba.urlencode(),
            "today": hoje,
            "yesterday": hoje - timedelta(days=1),
            "can_change": request.user.has_perm("juridico.change_publicacao"),
            "can_add": request.user.has_perm("juridico.add_publicacao"),
            "can_add_prazo": request.user.has_perm("juridico.add_prazo"),
            "has_filters": bool(busca or tribunal or de or ate or request.GET.get("urgentes")),
        },
    )


@login_required
@require_POST
def lote(request):
    """Concluir, descartar ou reabrir várias publicações de uma vez."""
    _require(request, "juridico.change_publicacao")
    acao = request.POST.get("acao")
    ids = [pk for pk in request.POST.getlist("ids") if pk.isdigit()]
    voltar = destino_seguro(request, reverse("record-list", args=["publicacoes"]))
    if acao not in ACOES or not ids:
        messages.error(request, "Selecione ao menos uma publicação e a ação.")
        return redirect(voltar)
    publicacoes = list(Publicacao.objects.filter(pk__in=ids))
    for publicacao in publicacoes:
        publicacao.marcar(acao)
    total = len(publicacoes)
    plural = "s" if total != 1 else ""
    messages.success(request, f"{total} publicação{'ões' if plural else ''} {ACOES[acao].format(s=plural)}.")
    return redirect(voltar)


@login_required
@require_POST
def tratar(request, pk):
    """Ações rápidas a partir da fila: concluir, descartar, reabrir ou aplicar o prazo sugerido."""
    _require(request, "juridico.change_publicacao")
    publicacao = Publicacao.objects.select_related("processo").filter(pk=pk).first()
    voltar = destino_seguro(request, reverse("record-list", args=["publicacoes"]))
    if not publicacao:
        messages.error(request, "Publicação não encontrada.")
        return redirect(voltar)
    acao = request.POST.get("acao")
    if acao in ACOES:
        publicacao.marcar(acao)
        messages.success(request, f"“{publicacao.titulo}” {ACOES[acao].format(s='')}.")
    elif acao == "criar_prazo":
        aplicar_prazo(request, publicacao)
    return redirect(voltar)


def aplicar_prazo(request, publicacao):
    _require(request, "juridico.add_prazo")
    try:
        dias = int(request.POST.get("dias") or publicacao.prazo_ia_dias or 0)
    except ValueError:
        dias = 0
    if not 1 <= dias <= 365:
        messages.error(request, "Informe o prazo em dias (de 1 a 365).")
        return None
    if not publicacao.processo_id:
        messages.error(
            request,
            "Vincule a publicação a um processo antes de criar o prazo (Editar → Processo).",
        )
        return None
    prazo = criar_prazo(publicacao, dias, request.user)
    messages.success(
        request,
        f"Prazo de {dias} dias úteis criado, vencendo em {prazo.data_vencimento:%d/%m/%Y}. "
        "Quando terminar de tratar, conclua a publicação.",
    )
    return prazo
