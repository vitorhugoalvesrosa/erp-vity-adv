"""Ficha do advogado: processos vinculados e busca dos processos da OAB no DJEN."""

import logging

from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from juridico.djen import DJENErro, configuracao_proxy, sincronizar_advogado
from juridico.models import Advogado, ProcessoEncontrado

logger = logging.getLogger(__name__)

PERIODOS = ((30, "Últimos 30 dias"), (90, "Últimos 3 meses"), (180, "Últimos 6 meses"), (365, "Último ano"))


def _require(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


def _link_cadastro(encontrado, advogado):
    partes = [p for p in (encontrado.polo_ativo, encontrado.polo_passivo) if p]
    titulo = " x ".join(partes) or encontrado.classe or encontrado.numero_cnj
    params = {
        "numero_cnj": encontrado.numero_cnj,
        "titulo": titulo[:255],
        "tribunal": encontrado.tribunal,
        "vara": encontrado.orgao[:120],
        "parte_contraria": encontrado.polo_passivo[:255],
        "observacoes": (
            f"Encontrado no DJEN pela {advogado.oab}. Classe: {encontrado.classe or '—'}. "
            f"Polo ativo: {encontrado.polo_ativo or '—'}. Polo passivo: {encontrado.polo_passivo or '—'}."
        )[:500],
        "encontrado": encontrado.pk,
    }
    query = urlencode(params) + "&" + urlencode([("advogados", a.pk) for a in encontrado.advogados.all()])
    return f"{reverse('record-create', args=['processos'])}?{query}"


@login_required
def advogado_detalhe(request, pk):
    _require(request, "juridico.view_advogado")
    advogado = get_object_or_404(Advogado, pk=pk)
    processos = advogado.processos.select_related("cliente").order_by("-atualizado_em")
    novos = list(
        advogado.processos_encontrados.filter(situacao=ProcessoEncontrado.Situacao.NOVO).prefetch_related("advogados")
    )
    for item in novos:
        item.link_cadastro = _link_cadastro(item, advogado)
    ignorados = advogado.processos_encontrados.filter(situacao=ProcessoEncontrado.Situacao.IGNORADO)
    return render(
        request,
        "core/advogado_detalhe.html",
        {
            "page_title": advogado.nome,
            "active_module": "advogados",
            "advogado": advogado,
            "processos": processos,
            "novos": novos,
            "ignorados": ignorados,
            "periodos": PERIODOS,
            "proxy_configurado": bool(configuracao_proxy()[0]),
            "can_search": request.user.has_perm("juridico.change_advogado"),
            "can_add_processo": request.user.has_perm("juridico.add_processo"),
        },
    )


@login_required
@require_POST
def advogado_buscar_djen(request, pk):
    _require(request, "juridico.change_advogado")
    advogado = get_object_or_404(Advogado, pk=pk)
    try:
        dias = int(request.POST.get("dias", 365))
    except ValueError:
        dias = 365
    dias = dias if dias in dict(PERIODOS) else 365
    try:
        resumo = sincronizar_advogado(advogado, dias=dias)
    except DJENErro as exc:
        messages.error(request, str(exc))
    except Exception as exc:  # nunca deixar a busca virar erro 500
        logger.exception("Falha inesperada na busca do DJEN para o advogado %s", advogado.pk)
        messages.error(
            request,
            f"Erro inesperado na busca ({type(exc).__name__}). Tente de novo; se repetir, verifique o log do Render.",
        )
    else:
        if not resumo["processos"]:
            messages.info(request, f"Nenhuma publicação da {advogado.oab} no período no DJEN.")
        else:
            texto = (
                f"{resumo['processos']} processo(s) encontrados em {resumo['publicacoes']} publicação(ões): "
                f"{resumo['vinculados']} já estavam no ERP e foram vinculados, {resumo['novos']} ainda não cadastrados."
            )
            if resumo.get("parceiros"):
                texto += f" {resumo['parceiros']} vínculo(s) de parceiros/associados citados nas mesmas publicações."
            messages.success(request, texto)
            if resumo.get("incompleto"):
                messages.warning(request, "Havia mais publicações do que o limite de uma busca. Busque com um período menor.")
    return redirect("advogado-detalhe", pk=advogado.pk)


def _link_parceiro(outro):
    params = {"nome": outro.get("nome", ""), "oab_numero": outro.get("oab_numero", ""),
              "oab_uf": outro.get("oab_uf", ""), "tipo": Advogado.Tipo.PARCEIRO}
    return f"{reverse('record-create', args=['advogados'])}?{urlencode(params)}"


@login_required
def encontrado_consulta(request, pk):
    """Consulta salva de um processo achado no DJEN: dados, publicações na íntegra e advogados citados."""
    _require(request, "juridico.view_advogado")
    encontrado = get_object_or_404(ProcessoEncontrado.objects.select_related("processo"), pk=pk)
    advogados = list(encontrado.advogados.all())
    cadastrados = {(a.oab_numero, a.oab_uf): a for a in Advogado.objects.all()}
    outros = []
    for outro in encontrado.outros_advogados or []:
        if not isinstance(outro, dict):
            continue
        item = dict(outro)
        item["cadastrado"] = cadastrados.get((outro.get("oab_numero"), outro.get("oab_uf")))
        item["link_cadastro"] = _link_parceiro(outro)
        outros.append(item)
    voltar = request.GET.get("advogado", "")
    advogado_origem = next((a for a in advogados if str(a.pk) == voltar), advogados[0] if advogados else None)
    return render(
        request,
        "core/djen_consulta.html",
        {
            "page_title": encontrado.numero_cnj,
            "active_module": "advogados",
            "encontrado": encontrado,
            "publicacoes": encontrado.publicacoes.all(),
            "advogados": advogados,
            "outros": outros,
            "advogado_origem": advogado_origem,
            "link_cadastro": (
                _link_cadastro(encontrado, advogado_origem)
                if advogado_origem and not encontrado.processo_id else ""
            ),
            "can_add_processo": request.user.has_perm("juridico.add_processo"),
            "can_add_advogado": request.user.has_perm("juridico.add_advogado"),
        },
    )


@login_required
def djen_consultas(request):
    """Todos os processos já encontrados no DJEN, com busca por número, parte ou tribunal."""
    _require(request, "juridico.view_advogado")
    itens, busca, situacao = _filtrar_encontrados(request)
    from django.core.paginator import Paginator

    page_obj = Paginator(itens, 30).get_page(request.GET.get("page"))
    return render(
        request,
        "core/djen_consultas.html",
        {
            "page_title": "Processos encontrados no DJEN",
            "active_module": "advogados",
            "page_obj": page_obj,
            "busca": busca,
            "situacao": situacao,
            "situacoes": ProcessoEncontrado.Situacao.choices,
            "consulta": _consulta(request),
        },
    )


@login_required
@require_POST
def encontrado_situacao(request, pk):
    _require(request, "juridico.change_advogado")
    encontrado = get_object_or_404(ProcessoEncontrado, pk=pk)
    acao = request.POST.get("acao")
    if acao == "ignorar" and encontrado.situacao == ProcessoEncontrado.Situacao.NOVO:
        encontrado.situacao = ProcessoEncontrado.Situacao.IGNORADO
    elif acao == "restaurar" and encontrado.situacao == ProcessoEncontrado.Situacao.IGNORADO:
        encontrado.situacao = ProcessoEncontrado.Situacao.NOVO
    encontrado.save(update_fields=["situacao", "atualizado_em"])
    voltar = request.POST.get("advogado", "")
    if voltar.isdigit():
        return redirect("advogado-detalhe", pk=int(voltar))
    return redirect("record-list", module="advogados")


def _consulta(request):
    params = request.GET.copy()
    params.pop("page", None)
    return params.urlencode()


def _filtrar_encontrados(request):
    from django.db.models import Q

    busca = (request.GET.get("q") or "").strip()[:100]
    situacao = request.GET.get("situacao", "")
    itens = ProcessoEncontrado.objects.prefetch_related("advogados").select_related("processo")
    if busca:
        itens = itens.filter(
            Q(numero_cnj__icontains=busca) | Q(polo_ativo__icontains=busca) | Q(polo_passivo__icontains=busca)
            | Q(tribunal__icontains=busca) | Q(classe__icontains=busca)
        )
    if situacao in ProcessoEncontrado.Situacao.values:
        itens = itens.filter(situacao=situacao)
    else:
        situacao = ""
    return itens, busca, situacao


@login_required
def djen_relatorio(request, formato):
    from .relatorios import Relatorio, limite_de_linhas, resposta_relatorio

    _require(request, "juridico.view_advogado")
    itens, busca, situacao = _filtrar_encontrados(request)
    total = itens.count()
    linhas = [
        [
            item.numero_cnj, item.tribunal, item.classe, item.polo_ativo, item.polo_passivo,
            ", ".join(adv.nome for adv in item.advogados.all()), item.get_situacao_display(),
            item.ultima_publicacao, item.total_publicacoes,
        ]
        for item in itens[: limite_de_linhas(formato)]
    ]
    filtros = []
    if situacao:
        filtros.append(f"Situação: {ProcessoEncontrado.Situacao(situacao).label}")
    if busca:
        filtros.append(f"Busca: {busca}")
    relatorio = Relatorio(
        titulo="Processos encontrados no DJEN",
        colunas=[("Número CNJ", "text"), ("Tribunal", "text"), ("Classe", "text"), ("Polo ativo", "text"),
                 ("Polo passivo", "text"), ("Advogados", "text"), ("Situação", "text"),
                 ("Última publicação", "date"), ("Publicações", "number")],
        linhas=linhas, filtros=filtros, usuario=request.user, total_registros=total,
    )
    return resposta_relatorio(relatorio, formato)
