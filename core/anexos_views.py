"""Anexos do cliente (RG, comprovantes, contratos assinados…), guardados no banco."""

import mimetypes
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from crm.documentos import sugerir_categoria
from crm.models import ANEXO_TAMANHO_MAXIMO, AnexoCliente, Conta

from .forms import ERPModelForm

# Abrir no navegador só formatos que não executam código; o resto é sempre baixado.
EXIBIR_NO_NAVEGADOR = {"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp", "text/plain"}
EXTENSOES_BLOQUEADAS = {".exe", ".bat", ".cmd", ".com", ".js", ".msi", ".ps1", ".scr", ".sh", ".vbs", ".html", ".htm", ".svg"}
MAX_POR_ENVIO = 10


def _require(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


class AnexoDadosForm(ERPModelForm):
    """Tipo, descrição, processo e validade do anexo (o arquivo em si não muda)."""

    class Meta:
        model = AnexoCliente
        fields = ("categoria", "descricao", "processo", "validade")

    def __init__(self, *args, conta, envio=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["processo"].queryset = conta.processos.order_by("-atualizado_em")
        self.fields["processo"].empty_label = "Nenhum (documento geral do cliente)"
        if envio:
            self.fields["categoria"].required = False
            self.fields["categoria"].choices = [("", "Detectar pelo nome do arquivo"), *AnexoCliente.Categoria.choices]
            self.fields["categoria"].initial = ""
            self.fields["descricao"].widget.attrs["placeholder"] = "Opcional, ex.: RG e CPF"


@login_required
@require_POST
def anexo_enviar(request, pk):
    _require(request, "crm.add_anexocliente")
    conta = get_object_or_404(Conta, pk=pk)
    arquivos = request.FILES.getlist("arquivos")
    dados = AnexoDadosForm(request.POST, conta=conta, envio=True)
    if not arquivos:
        messages.error(request, "Escolha pelo menos um arquivo.")
    elif len(arquivos) > MAX_POR_ENVIO:
        messages.error(request, f"Envie no máximo {MAX_POR_ENVIO} arquivos por vez.")
    elif not dados.is_valid():
        for erros in dados.errors.values():
            messages.error(request, " ".join(erros))
    else:
        descricao = dados.cleaned_data["descricao"].strip()[:255]
        salvos, recusados = 0, []
        for arquivo in arquivos:
            nome = Path(arquivo.name or "arquivo").name[:255]
            if Path(nome).suffix.lower() in EXTENSOES_BLOQUEADAS:
                recusados.append(f"{nome} (tipo de arquivo não permitido)")
                continue
            if arquivo.size > ANEXO_TAMANHO_MAXIMO:
                recusados.append(f"{nome} (maior que 10 MB)")
                continue
            tipo = mimetypes.guess_type(nome)[0] or "application/octet-stream"
            AnexoCliente.objects.create(
                conta=conta, nome_arquivo=nome, descricao=descricao, content_type=tipo,
                tamanho=arquivo.size, conteudo=arquivo.read(), enviado_por=request.user,
                categoria=dados.cleaned_data["categoria"] or sugerir_categoria(descricao, nome),
                processo=dados.cleaned_data["processo"], validade=dados.cleaned_data["validade"],
            )
            salvos += 1
        if salvos:
            messages.success(request, f"{salvos} anexo(s) salvo(s).")
        for item in recusados:
            messages.error(request, f"Não salvo: {item}.")
    return redirect(f"{_url_documentos(conta)}#anexos")


@login_required
def anexo_editar(request, pk, anexo_pk):
    _require(request, "crm.change_anexocliente")
    anexo = get_object_or_404(AnexoCliente.objects.defer("conteudo").select_related("conta"), pk=anexo_pk, conta_id=pk)
    form = AnexoDadosForm(request.POST if request.method == "POST" else None, instance=anexo, conta=anexo.conta)
    voltar = request.POST.get("voltar") if request.method == "POST" else request.GET.get("voltar")
    if not (voltar and url_has_allowed_host_and_scheme(voltar, allowed_hosts={request.get_host()}, require_https=request.is_secure())):
        voltar = ""
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Dados do documento “{anexo}” atualizados.")
        return redirect(voltar or f"{_url_documentos(anexo.conta)}#anexos")
    return render(
        request,
        "core/anexo_editar.html",
        {
            "page_title": f"Documento de {anexo.conta.nome}",
            "active_module": "documentos",
            "anexo": anexo,
            "form": form,
            "voltar": voltar,
        },
    )


def _url_documentos(conta):
    from django.urls import reverse

    return reverse("cliente-documentos", kwargs={"pk": conta.pk})


@login_required
def anexo_baixar(request, pk, anexo_pk):
    _require(request, "crm.view_anexocliente")
    anexo = get_object_or_404(AnexoCliente, pk=anexo_pk, conta_id=pk)
    inline = request.GET.get("ver") == "1" and anexo.content_type in EXIBIR_NO_NAVEGADOR
    response = HttpResponse(bytes(anexo.conteudo), content_type=anexo.content_type if inline else "application/octet-stream")
    nome = anexo.nome_arquivo.replace('"', "")
    response["Content-Disposition"] = f'{"inline" if inline else "attachment"}; filename="{nome}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox"
    return response


@login_required
@require_POST
def anexo_excluir(request, pk, anexo_pk):
    _require(request, "crm.delete_anexocliente")
    anexo = get_object_or_404(AnexoCliente, pk=anexo_pk, conta_id=pk)
    anexo.delete()
    messages.success(request, f"Anexo “{anexo}” excluído.")
    return redirect(f"{_url_documentos(anexo.conta)}#anexos")
