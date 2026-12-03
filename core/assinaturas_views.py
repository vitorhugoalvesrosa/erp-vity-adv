"""Assinatura de documentos: Autentique (clientes assinam pelo link) e ICP-Brasil (certificado A1 do escritório)."""

import logging
import re
import secrets
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from crm.models import AnexoCliente, Conta
from financeiro.models import Contrato
from juridico import autentique
from juridico.assinatura_icp import AssinaturaErro, assinar_pdf
from juridico.documentos import gerar_pdf, nome_arquivo
from juridico.models import DocumentoAssinatura, ModeloDocumento

from .models import IntegracaoAPI, integracao
from .relatorios import Relatorio, limite_de_linhas, resposta_relatorio

logger = logging.getLogger(__name__)
MAX_PDF = 10 * 1024 * 1024


def _require(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


def _criar(request, titulo, nome, conteudo, conta=None, origem=""):
    if not conteudo or bytes(conteudo[:4]) != b"%PDF":
        raise Http404("O documento não é um PDF.")
    return DocumentoAssinatura.objects.create(
        titulo=titulo[:200], nome_arquivo=Path(nome).name[:255] or "documento.pdf", arquivo=bytes(conteudo),
        conta=conta, origem=origem[:120], criado_por=request.user,
    )


@login_required
def assinatura_nova(request):
    """Cria o documento a partir de um modelo do cliente, um contrato, um anexo PDF ou um arquivo enviado."""
    _require(request, "juridico.add_documentoassinatura")
    if request.method == "POST":
        arquivo = request.FILES.get("arquivo")
        if not arquivo or arquivo.size > MAX_PDF:
            messages.error(request, "Envie um PDF de até 10 MB.")
            return redirect("assinaturas")
        conta = Conta.objects.filter(pk=request.POST.get("conta") or 0).first()
        conteudo = arquivo.read()
        if conteudo[:4] != b"%PDF":
            messages.error(request, "O arquivo precisa ser PDF.")
            return redirect("assinaturas")
        documento = _criar(request, request.POST.get("titulo") or arquivo.name, arquivo.name, conteudo, conta, "Arquivo enviado")
        return redirect("assinatura-detalhe", pk=documento.pk)

    from .documentos_views import _logo

    if request.GET.get("modelo") and request.GET.get("conta"):
        _require(request, "crm.view_conta")
        conta = get_object_or_404(Conta, pk=request.GET["conta"])
        modelo = get_object_or_404(ModeloDocumento, pk=request.GET["modelo"], ativo=True)
        conteudo = gerar_pdf(modelo, conta, data=timezone.localdate(), logo=_logo())
        documento = _criar(request, f"{modelo.nome} — {conta.nome}", nome_arquivo(modelo, conta, "pdf"), conteudo, conta, modelo.nome)
    elif request.GET.get("contrato"):
        _require(request, "financeiro.view_contrato")
        contrato = get_object_or_404(Contrato.objects.select_related("pedido_venda__proposta__conta"), pk=request.GET["contrato"])
        from .views import contract_pdf

        conteudo = contract_pdf(request, contrato.pk).content
        conta = contrato.pedido_venda.proposta.conta
        documento = _criar(request, f"Contrato {contrato.number} — {conta.nome}", f"{contrato.number}.pdf", conteudo, conta, "Contrato")
    elif request.GET.get("anexo"):
        _require(request, "crm.view_anexocliente")
        anexo = get_object_or_404(AnexoCliente, pk=request.GET["anexo"])
        documento = _criar(request, anexo.descricao or anexo.nome_arquivo, anexo.nome_arquivo, bytes(anexo.conteudo), anexo.conta, "Anexo do cliente")
    else:
        return redirect("assinaturas")
    return redirect("assinatura-detalhe", pk=documento.pk)


@login_required
def assinaturas(request):
    _require(request, "juridico.view_documentoassinatura")
    qs, busca, status = _filtrar_assinaturas(request)
    return render(
        request,
        "core/assinaturas.html",
        {
            "page_title": "Assinaturas",
            "active_module": "assinaturas",
            "page_obj": Paginator(qs, 30).get_page(request.GET.get("page")),
            "busca": busca,
            "status": status,
            "status_opcoes": DocumentoAssinatura.Status.choices,
            "consulta": _consulta(request),
            "clientes": Conta.objects.order_by("nome").only("pk", "nome")[:500],
            "autentique_ok": bool((c := integracao(IntegracaoAPI.Servico.AUTENTIQUE)) and c.tem_chave),
        },
    )


def _signatarios_do_post(post):
    nomes, emails = post.getlist("nome"), post.getlist("email")
    telefones, vias = post.getlist("telefone"), post.getlist("via")
    resultado = []
    for i, nome in enumerate(nomes[:10]):
        nome = nome.strip()[:100]
        email = (emails[i] if i < len(emails) else "").strip()[:254]
        telefone = re.sub(r"\D", "", telefones[i] if i < len(telefones) else "")[:13]
        via = vias[i] if i < len(vias) else "email"
        if not (nome or email or telefone):
            continue
        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise autentique.AutentiqueErro(f"E-mail inválido: {email}")
        resultado.append({"nome": nome, "email": email if via == "email" else "", "telefone": telefone, "via": via})
    return resultado


@login_required
def assinatura_detalhe(request, pk):
    _require(request, "juridico.view_documentoassinatura")
    documento = get_object_or_404(DocumentoAssinatura.objects.select_related("conta", "criado_por"), pk=pk)
    if request.method == "POST":
        _require(request, "juridico.change_documentoassinatura")
        acao = request.POST.get("acao")
        try:
            if acao == "enviar":
                autentique.enviar_documento(documento, _signatarios_do_post(request.POST))
                messages.success(request, "Documento enviado ao Autentique. Os signatários recebem o link (ou copie o link abaixo).")
            elif acao == "atualizar":
                autentique.atualizar(documento)
                messages.success(request, f"Situação: {documento.get_status_display()}.")
            elif acao == "cancelar":
                autentique.cancelar(documento)
                messages.success(request, "Envio cancelado.")
            elif acao == "icp":
                if not request.user.is_superuser and not request.user.has_perm("juridico.assinar_com_certificado"):
                    raise PermissionDenied
                if documento.id_autentique and documento.status not in (
                    DocumentoAssinatura.Status.ASSINADO, DocumentoAssinatura.Status.CANCELADO
                ):
                    raise AssinaturaErro("Aguarde o fim das assinaturas no Autentique (ou assine com o certificado antes de enviar).")
                assinado, titular = assinar_pdf(
                    documento.pdf_atual, motivo=f"Assinado digitalmente: {documento.titulo}"[:200], local="Rio de Janeiro - RJ"
                )
                documento.arquivo_assinado = assinado
                documento.icp_titular = titular[:255]
                documento.icp_em = timezone.now()
                documento.mensagem = f"Assinado com certificado ICP-Brasil de {titular}."
                documento.save()
                messages.success(request, documento.mensagem + " Confira em validar.iti.gov.br.")
        except (autentique.AutentiqueErro, AssinaturaErro) as exc:
            messages.error(request, str(exc))
        return redirect("assinatura-detalhe", pk=documento.pk)
    conta = documento.conta
    sugestao = [{"nome": conta.nome, "email": conta.email, "telefone": conta.telefone}] if conta else []
    return render(
        request,
        "core/assinatura_detalhe.html",
        {
            "page_title": documento.titulo,
            "active_module": "assinaturas",
            "documento": documento,
            "sugestao": sugestao,
            "autentique_ok": bool((c := integracao(IntegracaoAPI.Servico.AUTENTIQUE)) and c.tem_chave),
            "pode_icp": request.user.is_superuser or request.user.has_perm("juridico.assinar_com_certificado"),
            "can_change": request.user.has_perm("juridico.change_documentoassinatura"),
        },
    )


@login_required
def assinatura_baixar(request, pk, versao):
    _require(request, "juridico.view_documentoassinatura")
    documento = get_object_or_404(DocumentoAssinatura, pk=pk)
    if versao == "assinado" and documento.arquivo_assinado:
        conteudo, sufixo = bytes(documento.arquivo_assinado), "-assinado"
    elif versao == "original":
        conteudo, sufixo = bytes(documento.arquivo), ""
    else:
        raise Http404
    nome = Path(documento.nome_arquivo).stem.replace('"', "") + sufixo + ".pdf"
    response = HttpResponse(conteudo, content_type="application/pdf")
    response["Content-Disposition"] = f'{"inline" if request.GET.get("ver") else "attachment"}; filename="{nome}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


@csrf_exempt
@require_POST
def assinatura_webhook(request, token):
    """O Autentique avisa mudanças; o ERP consulta de novo os documentos citados no aviso."""
    config = integracao(IntegracaoAPI.Servico.AUTENTIQUE)
    if not config or not config.webhook_token or not secrets.compare_digest(token, config.webhook_token):
        return HttpResponse(status=401)
    corpo = request.body.decode("utf-8", "replace")[:200000]
    ids = set(re.findall(r"[0-9a-f]{40,64}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", corpo))
    atualizados = 0
    for documento in DocumentoAssinatura.objects.filter(id_autentique__in=ids)[:20]:
        try:
            autentique.atualizar(documento)
            atualizados += 1
        except autentique.AutentiqueErro:
            logger.warning("Webhook do Autentique: falha ao atualizar o documento %s", documento.pk, exc_info=True)
    return JsonResponse({"ok": True, "atualizados": atualizados})


def _consulta(request):
    params = request.GET.copy()
    params.pop("page", None)
    return params.urlencode()


def _filtrar_assinaturas(request):
    qs = DocumentoAssinatura.objects.select_related("conta").defer("arquivo", "arquivo_assinado")
    busca = (request.GET.get("q") or "").strip()[:100]
    status = request.GET.get("status", "")
    if busca:
        qs = qs.filter(Q(titulo__icontains=busca) | Q(conta__nome__icontains=busca))
    if status in DocumentoAssinatura.Status.values:
        qs = qs.filter(status=status)
    else:
        status = ""
    return qs, busca, status


@login_required
def assinaturas_relatorio(request, formato):
    _require(request, "juridico.view_documentoassinatura")
    qs, busca, status = _filtrar_assinaturas(request)
    total = qs.count()
    linhas = []
    for doc in qs[: limite_de_linhas(formato)]:
        signatarios = ", ".join(
            s.get("nome") or s.get("email") or "" for s in (doc.signatarios or []) if isinstance(s, dict)
        )
        linhas.append([
            doc.titulo, doc.conta.nome if doc.conta_id else "", doc.get_status_display(), signatarios,
            doc.icp_titular, doc.criado_em, doc.atualizado_em,
        ])
    filtros = []
    if status:
        filtros.append(f"Status: {DocumentoAssinatura.Status(status).label}")
    if busca:
        filtros.append(f"Busca: {busca}")
    relatorio = Relatorio(
        titulo="Assinaturas",
        colunas=[("Documento", "text"), ("Cliente", "text"), ("Status", "text"), ("Signatários", "text"),
                 ("Certificado ICP", "text"), ("Criado em", "datetime"), ("Atualizado em", "datetime")],
        linhas=linhas, filtros=filtros, usuario=request.user, total_registros=total,
    )
    return resposta_relatorio(relatorio, formato)
