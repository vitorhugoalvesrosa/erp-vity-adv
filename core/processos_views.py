"""Processos: os cadastrados no ERP e os encontrados no DJEN pelas OABs, numa tela só, com pesquisa."""

from datetime import date

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Prefetch, Q
from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST
from django.utils import timezone

from juridico import djen_automatico
from juridico.djen import configuracao_proxy, formatar_cnj
from juridico.models import Advogado, Processo, ProcessoEncontrado, somente_digitos

from .advogados_views import PERIODOS, _link_cadastro, buscar_e_avisar, processos_do_advogado

ABAS = (
    ("todos", "Todos"),
    ("erp", "No ERP"),
    ("djen", "Encontrados no DJEN"),
    ("ignorados", "Ignorados"),
)
POR_PAGINA = 30


def _busca_numero(texto):
    """Se o texto é um número CNJ (com ou sem pontuação), devolve-o formatado."""
    digitos = somente_digitos(texto)
    if len(digitos) == 20 and len(texto.strip()) <= 25:
        return formatar_cnj(digitos)
    return ""


def _filtro_erp(busca):
    numero = _busca_numero(busca)
    filtro = (
        Q(numero_cnj__icontains=numero or busca)
        | Q(titulo__icontains=busca)
        | Q(parte_contraria__icontains=busca)
        | Q(cliente__nome__icontains=busca)
        | Q(tribunal__icontains=busca)
        | Q(vara__icontains=busca)
        | Q(advogados__nome__icontains=busca)
        | Q(encontrados_djen__polo_ativo__icontains=busca)
        | Q(encontrados_djen__polo_passivo__icontains=busca)
        | Q(encontrados_djen__classe__icontains=busca)
    )
    if somente_digitos(busca) and not numero:
        filtro |= Q(advogados__oab_numero=somente_digitos(busca).lstrip("0"))
    return filtro


def _filtro_djen(busca):
    numero = _busca_numero(busca)
    filtro = (
        Q(numero_cnj__icontains=numero or busca)
        | Q(polo_ativo__icontains=busca)
        | Q(polo_passivo__icontains=busca)
        | Q(tribunal__icontains=busca)
        | Q(orgao__icontains=busca)
        | Q(classe__icontains=busca)
        | Q(advogados__nome__icontains=busca)
    )
    if somente_digitos(busca) and not numero:
        filtro |= Q(advogados__oab_numero=somente_digitos(busca).lstrip("0"))
    return filtro


def _linha_erp(processo):
    encontrado = next(iter(processo.encontrados_djen.all()), None)
    data = encontrado.ultima_publicacao if encontrado else None
    return {
        "origem": "erp",
        "pk": processo.pk,
        "numero": processo.numero_cnj,
        "classe": (encontrado.classe if encontrado else "") or processo.get_area_display(),
        "titulo": processo.titulo,
        "polo_ativo": encontrado.polo_ativo if encontrado else "",
        "polo_passivo": (encontrado.polo_passivo if encontrado else "") or processo.parte_contraria,
        "cliente": processo.cliente,
        "tribunal": processo.tribunal,
        "orgao": processo.vara or (encontrado.orgao if encontrado else ""),
        "advogados": list(processo.advogados.all()),
        "ultima_publicacao": data,
        "total_publicacoes": encontrado.total_publicacoes if encontrado else 0,
        "situacao": processo.get_status_display(),
        "tom": "success" if processo.status == Processo.Status.ATIVO else "neutral",
        "encontrado": encontrado,
        "ordem": data or timezone.localtime(processo.atualizado_em).date(),
        "responsavel": processo.responsavel,
    }


def _linha_djen(encontrado):
    advogados = list(encontrado.advogados.all())
    return {
        "origem": "djen",
        "pk": encontrado.pk,
        "numero": encontrado.numero_cnj,
        "classe": encontrado.classe,
        "titulo": " x ".join(p for p in (encontrado.polo_ativo, encontrado.polo_passivo) if p) or encontrado.classe,
        "polo_ativo": encontrado.polo_ativo,
        "polo_passivo": encontrado.polo_passivo,
        "cliente": None,
        "tribunal": encontrado.tribunal,
        "orgao": encontrado.orgao,
        "advogados": advogados,
        "ultima_publicacao": encontrado.ultima_publicacao,
        "total_publicacoes": encontrado.total_publicacoes,
        "situacao": "Ignorado" if encontrado.situacao == ProcessoEncontrado.Situacao.IGNORADO else "Não cadastrado",
        "tom": "neutral" if encontrado.situacao == ProcessoEncontrado.Situacao.IGNORADO else "warning",
        "encontrado": encontrado,
        "ignorado": encontrado.situacao == ProcessoEncontrado.Situacao.IGNORADO,
        "link_cadastro": _link_cadastro(encontrado, advogados[0]) if advogados else "",
        "ordem": encontrado.ultima_publicacao or date.min,
    }


def totais():
    erp = Processo.objects.count()
    soltos = ProcessoEncontrado.objects.filter(processo__isnull=True)
    djen = soltos.exclude(situacao=ProcessoEncontrado.Situacao.IGNORADO).count()
    return {
        "erp": erp,
        "djen": djen,
        "todos": erp + djen,
        "ignorados": soltos.filter(situacao=ProcessoEncontrado.Situacao.IGNORADO).count(),
    }


def _filtrar(request):
    """Abas e filtros da lista de processos (usados também no relatório)."""
    aba = request.GET.get("situacao") or "todos"
    if aba not in dict(ABAS):
        aba = "todos"
    busca = (request.GET.get("q") or "").strip()[:100]
    advogado_id = request.GET.get("advogado", "")
    advogado_id = advogado_id if advogado_id.isdigit() else ""
    tribunal = (request.GET.get("tribunal") or "").strip()[:30]
    status = request.GET.get("status", "")

    processos = Processo.objects.select_related("cliente", "responsavel").prefetch_related(
        "advogados", Prefetch("encontrados_djen", queryset=ProcessoEncontrado.objects.order_by("-ultima_publicacao"))
    )
    encontrados = ProcessoEncontrado.objects.filter(processo__isnull=True).prefetch_related("advogados")
    if aba == "ignorados":
        encontrados = encontrados.filter(situacao=ProcessoEncontrado.Situacao.IGNORADO)
    else:
        encontrados = encontrados.exclude(situacao=ProcessoEncontrado.Situacao.IGNORADO)
    if busca:
        processos = processos.filter(_filtro_erp(busca))
        encontrados = encontrados.filter(_filtro_djen(busca))
    if advogado_id:
        processos = processos.filter(advogados__pk=advogado_id)
        encontrados = encontrados.filter(advogados__pk=advogado_id)
    if tribunal:
        processos = processos.filter(tribunal__iexact=tribunal)
        encontrados = encontrados.filter(tribunal__iexact=tribunal)
    if status in Processo.Status.values:
        processos = processos.filter(status=status)
        encontrados = encontrados.none()

    linhas = []
    if aba in ("todos", "erp"):
        linhas += [_linha_erp(p) for p in processos.distinct()]
    if aba in ("todos", "djen", "ignorados"):
        linhas += [_linha_djen(e) for e in encontrados.distinct()]
    linhas.sort(key=lambda linha: (linha["ordem"], linha["numero"]), reverse=True)
    return {"linhas": linhas, "aba": aba, "busca": busca, "advogado_id": advogado_id, "tribunal": tribunal, "status": status}


@login_required
def lista(request):
    if not request.user.has_perm("juridico.view_processo"):
        raise PermissionDenied

    # Mantém a tela populada: advogados sem busca há mais de um dia são atualizados em segundo plano.
    djen_automatico.atualizar_vencidos()

    filtrado = _filtrar(request)
    linhas, aba, busca, advogado_id, tribunal, status = (
        filtrado["linhas"], filtrado["aba"], filtrado["busca"], filtrado["advogado_id"], filtrado["tribunal"], filtrado["status"]
    )
    page_obj = Paginator(linhas, POR_PAGINA).get_page(request.GET.get("page"))

    advogados = list(Advogado.objects.order_by("-ativo", "nome"))
    agora = timezone.now()
    buscando = [a for a in advogados if djen_automatico.em_andamento(a, agora)]
    filtros = request.GET.copy()
    filtros.pop("page", None)
    sem_aba = filtros.copy()
    sem_aba.pop("situacao", None)
    tribunais = sorted(
        {t for t in Processo.objects.values_list("tribunal", flat=True) if t}
        | {t for t in ProcessoEncontrado.objects.values_list("tribunal", flat=True) if t}
    )
    return render(request, "core/processos.html", {
        "page_title": "Processos",
        "active_module": "processos",
        "abas": ABAS,
        "aba": aba,
        "page_obj": page_obj,
        "busca": busca,
        "advogado_id": advogado_id,
        "tribunal": tribunal,
        "status": status,
        "status_choices": Processo.Status.choices,
        "advogados": advogados,
        "tribunais": tribunais,
        "buscando": buscando,
        "busca_automatica": djen_automatico.ativa(),
        "query_string": filtros.urlencode(),
        "query_sem_aba": sem_aba.urlencode(),
        "has_filters": bool(busca or advogado_id or tribunal or status),
        "totais": totais(),
        "ultima_busca": max((a.ultima_busca_em for a in advogados if a.ultima_busca_em), default=None),
        "can_add": request.user.has_perm("juridico.add_processo"),
        "can_change": request.user.has_perm("juridico.change_processo"),
        "can_ignore": request.user.has_perm("juridico.change_processo") or request.user.has_perm("juridico.change_advogado"),
        "can_add_advogado": request.user.has_perm("juridico.add_advogado"),
        "can_search": request.user.has_perm("juridico.change_advogado"),
        "periodos": PERIODOS,
        "proxy_configurado": bool(configuracao_proxy()[0]),
        "advogado_filtrado": next((a for a in advogados if str(a.pk) == advogado_id), None),
    })


@login_required
@require_POST
def buscar_djen(request):
    """Botão "Buscar no DJEN" da tela de Processos: um advogado na hora, ou todos em segundo plano."""
    if not request.user.has_perm("juridico.change_advogado"):
        raise PermissionDenied
    try:
        dias = int(request.POST.get("dias", 365))
    except ValueError:
        dias = 365
    dias = dias if dias in dict(PERIODOS) else 365
    advogado_id = request.POST.get("advogado", "")
    if advogado_id.isdigit():
        advogado = Advogado.objects.filter(pk=int(advogado_id)).first()
        if advogado:
            buscar_e_avisar(request, advogado, dias)
            return redirect(processos_do_advogado(advogado.pk))
    ativos = list(Advogado.objects.filter(ativo=True))
    if not ativos:
        messages.info(request, "Cadastre a OAB de um advogado para buscar os processos dele.")
        return redirect(processos_do_advogado())
    if not djen_automatico.ativa():
        for advogado in ativos:
            buscar_e_avisar(request, advogado, dias)
        return redirect(processos_do_advogado())
    agendados = sum(djen_automatico.agendar_busca(a, dias=dias) for a in ativos)
    if agendados:
        messages.info(
            request,
            f"Busca no DJEN iniciada para {agendados} advogado(s). Os processos aparecem aqui em alguns minutos.",
        )
    else:
        messages.info(request, "Já existe uma busca em andamento. Aguarde alguns minutos e atualize a página.")
    return redirect(processos_do_advogado())



@login_required
def relatorio(request, formato):
    from .relatorios import Relatorio, limite_de_linhas, resposta_relatorio

    if not request.user.has_perm("juridico.view_processo"):
        raise PermissionDenied
    filtrado = _filtrar(request)
    linhas = []
    for linha in filtrado["linhas"]:
        linhas.append([
            linha["numero"], linha["titulo"], linha["cliente"].nome if linha["cliente"] else "",
            linha["polo_ativo"], linha["polo_passivo"], linha["tribunal"], linha["orgao"],
            ", ".join(a.nome for a in linha["advogados"]), linha["situacao"], linha["ultima_publicacao"],
            linha["total_publicacoes"],
        ])
    filtros = [f"Aba: {dict(ABAS)[filtrado['aba']]}"]
    if filtrado["busca"]:
        filtros.append(f"Busca: {filtrado['busca']}")
    if filtrado["advogado_id"]:
        advogado = Advogado.objects.filter(pk=filtrado["advogado_id"]).first()
        if advogado:
            filtros.append(f"Advogado: {advogado.nome}")
    if filtrado["tribunal"]:
        filtros.append(f"Tribunal: {filtrado['tribunal']}")
    if filtrado["status"] in Processo.Status.values:
        filtros.append(f"Status: {Processo.Status(filtrado['status']).label}")
    relatorio = Relatorio(
        titulo="Processos",
        colunas=[("Número CNJ", "text"), ("Título", "text"), ("Cliente", "text"), ("Polo ativo", "text"),
                 ("Polo passivo", "text"), ("Tribunal", "text"), ("Órgão / vara", "text"), ("Advogados", "text"),
                 ("Situação", "text"), ("Última publicação", "date"), ("Publicações", "number")],
        linhas=linhas[: limite_de_linhas(formato)], filtros=filtros, usuario=request.user, total_registros=len(linhas),
    )
    return resposta_relatorio(relatorio, formato)
