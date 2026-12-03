"""Importação de clientes: envia a planilha, confere na tela e confirma."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import redirect, render

from crm import importacao
from crm.importacao import PlanilhaInvalida

from .cep import consultar_cep

SESSAO = "importacao_clientes"
TAMANHO_MAXIMO = 5 * 1024 * 1024
FILTROS = {
    "": None,
    "novos": ("novo",),
    "atualizar": ("atualizar",),
    "ignorar": ("ignorar",),
    "erros": ("erro",),
}


def _require(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


@login_required
def clientes_modelo(request):
    _require(request, "crm.add_conta")
    response = HttpResponse(
        importacao.gerar_modelo(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="modelo-importacao-clientes.xlsx"'
    return response


@login_required
def clientes_importar(request):
    _require(request, "crm.add_conta")
    pode_atualizar = request.user.has_perm("crm.change_conta")
    pendente = request.session.get(SESSAO)

    if request.method == "POST":
        acao = request.POST.get("acao")
        if acao == "cancelar":
            request.session.pop(SESSAO, None)
            messages.info(request, "Importação cancelada. Nada foi gravado.")
            return redirect("clientes-importar")

        if acao == "confirmar":
            if not pendente:
                messages.error(request, "A conferência expirou. Envie a planilha de novo.")
                return redirect("clientes-importar")
            itens = pendente["itens"]
            if any(item["acao"] == "atualizar" for item in itens) and not pode_atualizar:
                raise PermissionDenied
            resultado = importacao.importar(itens)
            request.session.pop(SESSAO, None)
            partes = []
            if resultado["criados"]:
                partes.append(f"{resultado['criados']} cliente(s) cadastrado(s)")
            if resultado["atualizados"]:
                partes.append(f"{resultado['atualizados']} atualizado(s)")
            if resultado["ignorados"]:
                partes.append(f"{resultado['ignorados']} sem alteração")
            recusadas = sum(1 for item in itens if item["acao"] == "erro")
            if recusadas:
                partes.append(f"{recusadas} linha(s) com erro não importada(s)")
            messages.success(request, "Importação concluída: " + ", ".join(partes or ["nada a gravar"]) + ".")
            return redirect("record-list", module="contas")

        arquivo = request.FILES.get("arquivo")
        if not arquivo:
            messages.error(request, "Escolha a planilha para importar.")
        elif arquivo.size > TAMANHO_MAXIMO:
            messages.error(request, "A planilha passa de 5 MB. Divida o arquivo e tente de novo.")
        else:
            try:
                registros = importacao.ler_planilha(arquivo, arquivo.name)
            except PlanilhaInvalida as exc:
                messages.error(request, str(exc))
            else:
                atualizar = pode_atualizar and request.POST.get("atualizar") == "1"
                itens = importacao.analisar(
                    registros,
                    atualizar_existentes=atualizar,
                    completar_cep=request.POST.get("completar_cep") == "1",
                    consultar_cep=consultar_cep,
                )
                request.session[SESSAO] = {
                    "arquivo": arquivo.name[:120],
                    "atualizar": atualizar,
                    "itens": itens,
                }
        return redirect("clientes-importar")

    filtro = request.GET.get("ver", "")
    itens = pendente["itens"] if pendente else []
    visiveis = itens
    if FILTROS.get(filtro):
        visiveis = [item for item in itens if item["acao"] in FILTROS[filtro]]
    return render(
        request,
        "core/clientes_importar.html",
        {
            "page_title": "Importar clientes",
            "active_module": "contas",
            "pendente": pendente,
            "itens": visiveis,
            "resumo": importacao.resumo(itens) if pendente else None,
            "filtro": filtro,
            "pode_atualizar": pode_atualizar,
            "colunas": [(campo, titulo, obrigatorio) for campo, titulo, _l, obrigatorio, _a in importacao.COLUNAS],
            "max_linhas": importacao.MAX_LINHAS,
        },
    )
