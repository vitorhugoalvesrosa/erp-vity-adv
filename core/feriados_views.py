"""Calendário de feriados usado na contagem dos prazos, com a lei de cada data."""

import json
import urllib.error
import urllib.request

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from juridico import feriados as regras
from juridico.models import UFS, FeriadoCadastrado

from . import relatorios

BRASILAPI = "https://brasilapi.com.br/api/feriados/v1/{ano}"
ROTULOS = {
    "nacional": "Nacional",
    "forense": "Forense",
    "estadual": "Estadual",
    "municipal": "Municipal",
    "tribunal": "Ato do tribunal",
    "prorrogacao": "Prorrogação",
}
DIAS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")


def _require(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


def _ano(texto):
    hoje = timezone.localdate()
    try:
        ano = int(texto)
    except (TypeError, ValueError):
        return hoje.year
    return ano if 2000 <= ano <= 2100 else hoje.year


def _filtros(request):
    uf = request.GET.get("uf", "")
    uf = uf if uf in dict(UFS) else ""
    municipio = " ".join((request.GET.get("municipio") or "").split())[:120]
    federal = request.GET.get("federal") == "1"
    estadual = request.GET.get("estadual") == "1" and bool(uf) and not federal
    local = regras.Local(uf=uf, municipio=municipio if uf else "", federal=federal, estadual=estadual)
    if estadual:
        local.tribunal = "TJDFT" if uf == "DF" else f"TJ{uf}"
    return _ano(request.GET.get("ano")), local


@login_required
def calendario(request):
    _require(request, "juridico.view_feriadocadastrado")
    ano, local = _filtros(request)
    datas = regras.feriados_do_ano(ano, local)
    lista = sorted(list(datas.values()) + list(regras.prorrogacoes(ano, local).values()), key=lambda f: f.data)
    if relatorios.formato_pedido(request):
        return relatorios.exportar(
            request,
            f"Feriados {ano}",
            [("Data", "date"), ("Dia", "text"), ("Feriado", "text"), ("Abrangência", "text"), ("Lei / fundamento", "text")],
            [[f.data, DIAS[f.data.weekday()], f.nome, ROTULOS.get(f.abrangencia, f.abrangencia), f.fundamento] for f in lista],
            filtros=relatorios.filtros_usados(
                ("UF", local.uf), ("Município", local.municipio), ("Justiça Federal", "sim" if local.federal else ""),
                ("Justiça estadual", local.tribunal if local.estadual else ""),
            ),
        )
    municipios = sorted(
        set(FeriadoCadastrado.objects.filter(uf=local.uf).exclude(municipio="").values_list("municipio", flat=True))
        | ({regras.CAPITAIS[local.uf]} if local.uf else set())
    )
    return render(
        request,
        "core/feriados.html",
        {
            "page_title": "Feriados",
            "active_module": "feriados",
            "ano": ano,
            "anos": range(timezone.localdate().year - 1, timezone.localdate().year + 3),
            "local": local,
            "ufs": [uf for uf, _ in UFS],
            "municipios": municipios,
            "feriados": [
                {"f": f, "dia": DIAS[f.data.weekday()], "fim_de_semana": f.data.weekday() >= 5,
                 "rotulo": ROTULOS.get(f.abrangencia, f.abrangencia)}
                for f in lista
            ],
            "cadastrados": FeriadoCadastrado.objects.filter(uf=local.uf) if local.uf else FeriadoCadastrado.objects.filter(uf=""),
            "sem_municipais": local.municipio and not any(f.abrangencia == "municipal" for f in lista),
            "can_add": request.user.has_perm("juridico.add_feriadocadastrado"),
            "can_change": request.user.has_perm("juridico.change_feriadocadastrado"),
        },
    )


def buscar_brasilapi(ano, abrir=urllib.request.urlopen):
    """Feriados nacionais do ano na BrasilAPI: [(data ISO, nome)]."""
    requisicao = urllib.request.Request(BRASILAPI.format(ano=ano), headers={"User-Agent": "erp-juridico"})
    with abrir(requisicao, timeout=15) as resposta:
        dados = json.loads(resposta.read().decode("utf-8"))
    return [(str(item.get("date", "")), str(item.get("name", ""))) for item in dados if isinstance(item, dict)]


@login_required
@require_POST
def conferir(request):
    """Confere os feriados nacionais do sistema com a BrasilAPI e avisa as diferenças."""
    _require(request, "juridico.view_feriadocadastrado")
    ano = _ano(request.POST.get("ano"))
    voltar = f"{reverse('feriados')}?ano={ano}"
    try:
        externos = buscar_brasilapi(ano)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        messages.error(request, "Não foi possível consultar a BrasilAPI agora. Tente de novo em alguns minutos.")
        return redirect(voltar)
    nossos = {f.data.isoformat() for f in regras.nacionais(ano) + regras.forenses(ano)}
    faltando = [(data, nome) for data, nome in externos if data not in nossos and nome.lower() != "páscoa"]
    if faltando:
        messages.warning(
            request,
            "A BrasilAPI lista datas que não estão no sistema: "
            + "; ".join(f"{data[8:10]}/{data[5:7]} {nome}" for data, nome in faltando)
            + ". Se forem feriados de fato, cadastre-os nesta tela.",
        )
    else:
        messages.success(
            request,
            f"Feriados nacionais de {ano} conferidos com a BrasilAPI: {len(externos)} datas, todas consideradas no cálculo.",
        )
    return redirect(voltar)
