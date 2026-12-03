"""Documentos do cliente: procurações e declarações preenchidas com a qualificação."""

import zipfile
from pathlib import Path
from io import BytesIO

from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify
from pypdf import PdfWriter

from crm.documentos import checklist
from crm.models import AnexoCliente, Conta
from juridico.documentos import campos_faltando, formatar_documento, gerar_docx, gerar_pdf, nome_arquivo
from juridico.models import ModeloDocumento

from .anexos_views import AnexoDadosForm
from .models import CompanyProfile
from .relatorios import Relatorio, limite_de_linhas, resposta_relatorio

TIPOS = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _require(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


def _modelos_para(conta):
    modelos = ModeloDocumento.objects.filter(ativo=True)
    if conta.tipo_pessoa in (Conta.TipoPessoa.PF, Conta.TipoPessoa.PJ):
        modelos = modelos.filter(aplica_a=conta.tipo_pessoa)
    return modelos


@login_required
def cliente_documentos(request, pk):
    _require(request, "crm.view_conta")
    conta = get_object_or_404(Conta, pk=pk)
    modelos = list(_modelos_para(conta))
    for modelo in modelos:
        modelo.faltando = campos_faltando(modelo, conta)
    anexos = categorias_presentes = None
    categoria = request.GET.get("categoria", "")
    if request.user.has_perm("crm.view_anexocliente"):
        todos = list(conta.anexos.defer("conteudo").select_related("enviado_por", "processo"))
        categorias_presentes = [
            (valor, rotulo, sum(1 for a in todos if a.categoria == valor))
            for valor, rotulo in AnexoCliente.Categoria.choices
            if any(a.categoria == valor for a in todos)
        ]
        anexos = [a for a in todos if a.categoria == categoria] if categoria else todos
    return render(
        request,
        "core/cliente_documentos.html",
        {
            "page_title": f"Documentos de {conta.nome}",
            "active_module": "contas",
            "conta": conta,
            "documento_formatado": formatar_documento(conta.documento),
            "modelos": modelos,
            "tipo_definido": conta.tipo_pessoa in (Conta.TipoPessoa.PF, Conta.TipoPessoa.PJ),
            "can_edit": request.user.has_perm("crm.change_conta"),
            "can_edit_modelos": request.user.has_perm("juridico.change_modelodocumento"),
            "anexos": anexos,
            "checklist": checklist(conta, anexos) if anexos is not None else None,
            "categoria_filtro": categoria,
            "categorias_presentes": categorias_presentes,
            "form_anexo": AnexoDadosForm(conta=conta, envio=True, auto_id="anexo-%s"),
            "can_add_anexo": request.user.has_perm("crm.add_anexocliente"),
            "can_change_anexo": request.user.has_perm("crm.change_anexocliente"),
            "can_delete_anexo": request.user.has_perm("crm.delete_anexocliente"),
        },
    )


@login_required
def cliente_documento_gerar(request, pk, modelo_pk, formato):
    _require(request, "crm.view_conta")
    if formato not in TIPOS:
        raise Http404
    conta = get_object_or_404(Conta, pk=pk)
    modelo = get_object_or_404(ModeloDocumento, pk=modelo_pk, ativo=True)
    data = None if request.GET.get("data") == "branco" else timezone.localdate()
    logo = _logo()
    gerar = gerar_pdf if formato == "pdf" else gerar_docx
    response = HttpResponse(gerar(modelo, conta, data=data, logo=logo), content_type=TIPOS[formato])
    disposicao = "inline" if formato == "pdf" else "attachment"
    response["Content-Disposition"] = f'{disposicao}; filename="{nome_arquivo(modelo, conta, formato)}"'
    return response


LOGO_DOCUMENTOS = Path(__file__).resolve().parent.parent / "juridico" / "assets" / "logo-documentos.png"


def _logo():
    """Logo dos documentos gerados: o do escritório (Benites Silva), guardado no sistema.

    Sem o arquivo, usa o logo enviado em Identidade visual.
    """
    if LOGO_DOCUMENTOS.exists():
        return LOGO_DOCUMENTOS.read_bytes()
    perfil = CompanyProfile.objects.first()
    return bytes(perfil.logo_data) if perfil and perfil.has_logo else None


@login_required
def cliente_documentos_lote(request, pk):
    """Vários documentos de uma vez: PDF num arquivo só (um por página) ou Word em .zip."""
    _require(request, "crm.view_conta")
    conta = get_object_or_404(Conta, pk=pk)
    formato = request.GET.get("formato", "pdf")
    if formato not in TIPOS:
        raise Http404
    modelos = _modelos_para(conta)
    if request.GET.get("todos") != "1":
        ids = [int(valor) for valor in request.GET.getlist("modelos") if valor.isdigit()]
        modelos = modelos.filter(pk__in=ids)
    modelos = list(modelos)
    if not modelos:
        messages.error(request, "Selecione ao menos um documento para baixar.")
        return redirect("cliente-documentos", pk=conta.pk)

    data = None if request.GET.get("data") == "branco" else timezone.localdate()
    logo = _logo()
    base = f"documentos-{slugify(conta.nome)[:50] or conta.pk}"
    if formato == "pdf":
        juntos = PdfWriter()
        for modelo in modelos:
            juntos.append(BytesIO(gerar_pdf(modelo, conta, data=data, logo=logo)))
        buffer = BytesIO()
        juntos.write(buffer)
        response = HttpResponse(buffer.getvalue(), content_type=TIPOS["pdf"])
        response["Content-Disposition"] = f'attachment; filename="{base}.pdf"'
        return response

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as pacote:
        for numero, modelo in enumerate(modelos, start=1):
            nome = f"{numero:02d}-{nome_arquivo(modelo, conta, 'docx')}"
            pacote.writestr(nome, gerar_docx(modelo, conta, data=data, logo=logo))
    response = HttpResponse(buffer.getvalue(), content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="{base}.zip"'
    return response


SITUACOES = {
    "vencidos": "Vencidos",
    "a_vencer": "Vencem em 30 dias",
    "sem_tipo": "Sem tipo definido",
}


@login_required
def documentos_central(request):
    """Todos os documentos anexados dos clientes, com busca e filtros."""
    _require(request, "crm.view_anexocliente")
    hoje = timezone.localdate()
    base = AnexoCliente.objects.defer("conteudo").select_related("conta", "processo", "enviado_por")
    filtros = filtrar_documentos(request.GET, base, hoje)
    page_obj = Paginator(filtros["queryset"], 30).get_page(request.GET.get("page"))
    consulta = request.GET.copy()
    consulta.pop("page", None)
    return render(
        request,
        "core/documentos_central.html",
        {
            "page_title": "Documentos dos clientes",
            "active_module": "documentos",
            "page_obj": page_obj,
            "busca": filtros["busca"],
            "categoria": filtros["categoria"],
            "situacao": filtros["situacao"],
            "categorias": AnexoCliente.Categoria.choices,
            "situacoes": SITUACOES,
            "consulta": consulta.urlencode(),
            "kpis": {
                "total": base.count(),
                "vencidos": base.filter(validade__lt=hoje).count(),
                "a_vencer": base.filter(validade__gte=hoje, validade__lte=hoje + timedelta(days=30)).count(),
                "sem_tipo": base.filter(categoria=AnexoCliente.Categoria.OUTRO).count(),
            },
            "can_change_anexo": request.user.has_perm("crm.change_anexocliente"),
        },
    )


@login_required
def documentos_relatorio(request, formato):
    _require(request, "crm.view_anexocliente")
    hoje = timezone.localdate()
    base = AnexoCliente.objects.defer("conteudo").select_related("conta", "processo")
    filtros = filtrar_documentos(request.GET, base, hoje)
    queryset = filtros["queryset"]
    total = queryset.count()
    linhas = [
        [
            anexo.conta.nome,
            anexo.conta.documento,
            anexo.get_categoria_display(),
            anexo.descricao or anexo.nome_arquivo,
            anexo.processo.numero_cnj if anexo.processo_id else "",
            anexo.validade,
            {"vencido": "Vencido", "a_vencer": "Vence em até 30 dias", "valido": "Válido"}.get(anexo.situacao_validade, ""),
            anexo.enviado_em,
        ]
        for anexo in queryset[: limite_de_linhas(formato)]
    ]
    aplicados = []
    if filtros["busca"]:
        aplicados.append(f"Busca: {filtros['busca']}")
    if filtros["categoria"]:
        aplicados.append(f"Tipo: {AnexoCliente.Categoria(filtros['categoria']).label}")
    if filtros["situacao"]:
        aplicados.append(f"Validade: {SITUACOES[filtros['situacao']]}")
    relatorio = Relatorio(
        titulo="Documentos dos clientes",
        colunas=[
            ("Cliente", "text"), ("CPF/CNPJ", "text"), ("Tipo", "text"), ("Documento", "text"), ("Processo", "text"),
            ("Válido até", "date"), ("Situação", "text"), ("Enviado em", "datetime"),
        ],
        linhas=linhas, filtros=aplicados, usuario=request.user, total_registros=total,
    )
    return resposta_relatorio(relatorio, formato)


def filtrar_documentos(params, queryset, hoje):
    busca = (params.get("q") or "").strip()
    categoria = params.get("categoria", "")
    situacao = params.get("situacao", "")
    if busca:
        queryset = queryset.filter(
            Q(conta__nome__icontains=busca)
            | Q(conta__documento__icontains=busca)
            | Q(nome_arquivo__icontains=busca)
            | Q(descricao__icontains=busca)
            | Q(processo__numero_cnj__icontains=busca)
        )
    if categoria in AnexoCliente.Categoria.values:
        queryset = queryset.filter(categoria=categoria)
    else:
        categoria = ""
    if situacao == "vencidos":
        queryset = queryset.filter(validade__lt=hoje).order_by("validade")
    elif situacao == "a_vencer":
        queryset = queryset.filter(validade__gte=hoje, validade__lte=hoje + timedelta(days=30)).order_by("validade")
    elif situacao == "sem_tipo":
        queryset = queryset.filter(categoria=AnexoCliente.Categoria.OUTRO)
    else:
        situacao = ""
    return {"queryset": queryset, "busca": busca, "categoria": categoria, "situacao": situacao}
