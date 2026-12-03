"""Cobrança bancária: configuração da conta, emissão, acompanhamento e webhook de baixa automática."""

import json
import logging
import secrets
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from financeiro import cobranca as servico
from financeiro.bancos import PROVEDORES
from financeiro.bancos import provedor as provedor_de
from financeiro.models import Cobranca, ConfiguracaoCobranca, ContaReceber, TaxaCartao

from .configuration_forms import ConfiguracaoCobrancaForm
from .forms import CobrancaForm
from .relatorios import Relatorio, limite_de_linhas, resposta_relatorio

logger = logging.getLogger(__name__)


def _require(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


# --- Contas bancárias (administrador) ----------------------------------------------------


def _superuser(request):
    if not request.user.is_superuser:
        raise PermissionDenied


def _webhook_url(request, config):
    servico.garantir_webhook_token(config)
    return request.build_absolute_uri(reverse("cobranca-webhook", args=[config.pk, config.webhook_token]))


@login_required
def banco_configuracao(request):
    """Lista as contas conectadas e os bancos disponíveis."""
    _superuser(request)
    contas = list(ConfiguracaoCobranca.objects.all())
    for conta in contas:
        conta.banco = PROVEDORES[conta.provedor]
    return render(
        request,
        "core/settings/banco_configuracao.html",
        {
            "page_title": "Banco e cobranças",
            "active_module": "integracoes",
            "contas": contas,
            "bancos": [
                {"codigo": b.codigo, "nome": b.nome, "descricao": b.descricao, "formas": sorted(Cobranca.Forma(f).label for f in b.formas),
                 "max_parcelas": b.max_parcelas}
                for b in PROVEDORES.values()
            ],
        },
    )


@login_required
def banco_conta(request, pk=None, provedor=None):
    _superuser(request)
    config = get_object_or_404(ConfiguracaoCobranca, pk=pk) if pk else None
    codigo = config.provedor if config else provedor
    if codigo not in PROVEDORES:
        raise Http404
    banco = PROVEDORES[codigo]
    if config and request.method == "POST" and request.POST.get("action"):
        acao = request.POST["action"]
        if acao == "test":
            ok, mensagem = servico.testar_conexao(config)
            (messages.success if ok else messages.error)(request, mensagem)
        elif acao == "novo-token":
            config.webhook_token = secrets.token_urlsafe(32)
            config.save(update_fields=["webhook_token"])
            messages.warning(request, "Novo token gerado. Atualize a URL do webhook no banco.")
        elif acao == "registrar-webhook":
            try:
                messages.success(request, provedor_de(config).registrar_webhook(_webhook_url(request, config)))
            except servico.CobrancaErro as exc:
                messages.error(request, str(exc))
        elif acao == "padrao":
            config.padrao = True
            config.save()
            messages.success(request, f"{config} agora é a conta padrão.")
        return redirect("banco-conta", pk=config.pk)
    form = ConfiguracaoCobrancaForm(
        request.POST if request.method == "POST" else None, request.FILES if request.method == "POST" else None,
        instance=config, provedor=codigo,
    )
    if request.method == "POST" and form.is_valid():
        salvo = form.save()
        messages.success(request, "Conta salva. Use “Testar conexão” e configure o webhook.")
        return redirect("banco-conta", pk=salvo.pk)
    return render(
        request,
        "core/settings/banco_conta.html",
        {
            "page_title": config or f"Conectar {banco.nome}",
            "active_module": "integracoes",
            "form": form,
            "config": config,
            "banco": banco,
            "webhook_url": _webhook_url(request, config) if config else "",
        },
    )


@login_required
@require_POST
def banco_conta_remover(request, pk):
    _superuser(request)
    config = get_object_or_404(ConfiguracaoCobranca, pk=pk)
    if config.cobrancas.exists():
        config.ativa = False
        config.api_key_encrypted = config.client_secret_encrypted = b""
        config.certificado_encrypted = config.chave_privada_encrypted = b""
        config.padrao = False
        config.save()
        messages.success(request, "Conta desativada e credenciais apagadas (o histórico de cobranças foi mantido).")
    else:
        config.delete()
        messages.success(request, "Conta removida e credenciais apagadas.")
    return redirect("banco-configuracao")


# --- Emissão e acompanhamento ------------------------------------------------------------


@login_required
def cobranca_nova(request, conta_receber_pk):
    _require(request, "financeiro.add_cobranca")
    parcela = get_object_or_404(ContaReceber.objects.select_related("conta", "pedido_venda"), pk=conta_receber_pk)
    contas = servico.contas_utilizaveis()
    padrao = servico.configuracao()
    form = CobrancaForm(request.POST or None, contas=contas, inicial=padrao)
    if request.method == "POST" and form.is_valid():
        config = ConfiguracaoCobranca.objects.get(pk=form.cleaned_data["conta"])
        try:
            cobranca = servico.emitir(
                parcela, form.cleaned_data["forma"], parcelas=form.cleaned_data["parcelas"],
                repassar_taxa=form.cleaned_data["repassar_taxa"], usuario=request.user, config_id=config.pk,
                webhook_url=_webhook_url(request, config),
            )
        except servico.CobrancaErro as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Cobrança gerada no banco. Envie o link ao cliente; a baixa é automática.")
            return redirect("cobranca-detalhe", pk=cobranca.pk)
    capacidades = {
        str(c.pk): {"formas": sorted(PROVEDORES[c.provedor].formas), "max": PROVEDORES[c.provedor].max_parcelas,
                    "sandbox": c.ambiente == "sandbox", "banco": PROVEDORES[c.provedor].nome}
        for c in contas
    }
    return render(
        request,
        "core/cobranca_nova.html",
        {
            "page_title": "Gerar cobrança",
            "active_module": "recebiveis",
            "parcela": parcela,
            "form": form,
            "simulacao": servico.simular_cartao(parcela.valor_parcela),
            "configurada": bool(contas),
            "capacidades": capacidades,
        },
    )


@login_required
def cobranca_detalhe(request, pk):
    _require(request, "financeiro.view_cobranca")
    cobranca = get_object_or_404(Cobranca.objects.select_related("conta_receber__conta"), pk=pk)
    link = cobranca.link_pagamento or cobranca.link_boleto
    texto = (
        f"Olá, {cobranca.cliente.nome.split()[0]}! Segue o link para pagamento de R$ {cobranca.valor:.2f}".replace(".", ",")
        + f" com vencimento em {cobranca.vencimento:%d/%m/%Y}: {link}"
    )
    telefone = "".join(ch for ch in cobranca.cliente.telefone if ch.isdigit())
    if telefone and not telefone.startswith("55") and len(telefone) in (10, 11):
        telefone = f"55{telefone}"
    return render(
        request,
        "core/cobranca_detalhe.html",
        {
            "page_title": f"Cobrança #{cobranca.pk}",
            "active_module": "cobrancas",
            "cobranca": cobranca,
            "whatsapp": f"https://wa.me/{telefone}?text={quote(texto)}" if link else "",
            "can_change": request.user.has_perm("financeiro.change_cobranca"),
        },
    )


@login_required
@require_POST
def cobranca_atualizar(request, pk):
    _require(request, "financeiro.view_cobranca")
    cobranca = get_object_or_404(Cobranca, pk=pk)
    try:
        cobranca = servico.atualizar(cobranca)
    except servico.CobrancaErro as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Situação no banco: {cobranca.get_status_display()}.")
    return redirect("cobranca-detalhe", pk=pk)


@login_required
@require_POST
def cobranca_cancelar(request, pk):
    _require(request, "financeiro.change_cobranca")
    cobranca = get_object_or_404(Cobranca, pk=pk)
    try:
        servico.cancelar(cobranca)
    except servico.CobrancaErro as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Cobrança cancelada no banco.")
    return redirect("cobranca-detalhe", pk=pk)


@login_required
def cobrancas(request):
    _require(request, "financeiro.view_cobranca")
    qs, busca, status = _filtrar_cobrancas(request)
    params = request.GET.copy()
    params.pop("page", None)
    return render(
        request,
        "core/cobrancas.html",
        {
            "page_title": "Cobranças",
            "active_module": "cobrancas",
            "page_obj": Paginator(qs, 30).get_page(request.GET.get("page")),
            "busca": busca,
            "status": status,
            "status_opcoes": Cobranca.Status.choices,
            "configurada": bool(servico.contas_utilizaveis()),
            "consulta": params.urlencode(),
        },
    )


@login_required
def simulador_cartao(request):
    _require(request, "financeiro.view_taxacartao")
    texto = (request.GET.get("valor") or "100").strip()
    if "," in texto:  # aceita 1.234,56
        texto = texto.replace(".", "").replace(",", ".")
    try:
        valor = Decimal(texto)
    except InvalidOperation:
        valor = Decimal("100")
    if not valor.is_finite():
        valor = Decimal("100")
    valor = max(Decimal("1"), min(valor, Decimal("1000000")))
    return render(
        request,
        "core/simulador_cartao.html",
        {
            "page_title": "Simulador do cartão",
            "active_module": "taxas-cartao",
            "valor": valor,
            "simulacao": servico.simular_cartao(valor),
            "can_change": request.user.has_perm("financeiro.change_taxacartao"),
            "tem_taxas": TaxaCartao.objects.exists(),
        },
    )


@login_required
def cobranca_pdf(request, pk):
    _require(request, "financeiro.view_cobranca")
    cobranca = get_object_or_404(Cobranca, pk=pk)
    try:
        conteudo = servico.pdf_boleto(cobranca)
    except servico.CobrancaErro as exc:
        messages.error(request, str(exc))
        return redirect("cobranca-detalhe", pk=pk)
    response = HttpResponse(conteudo, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="boleto-{cobranca.pk}.pdf"'
    return response


# --- Webhook (o banco avisa o pagamento) -------------------------------------------------


@csrf_exempt
def cobranca_webhook(request, config_id, token):
    if request.method not in ("POST", "GET"):
        return HttpResponse(status=405)
    config = ConfiguracaoCobranca.objects.filter(pk=config_id).first()
    if not config or not config.webhook_token or not secrets.compare_digest(token, config.webhook_token):
        logger.warning("Webhook de cobrança recusado: conta ou token inválido.")
        return HttpResponse(status=401)
    if request.method == "GET":
        return JsonResponse({"ok": True})  # alguns bancos testam a URL com GET
    try:
        servico.processar_webhook(config, request)
    except servico.CobrancaErro:
        logger.warning("Webhook de cobrança: banco indisponível ao confirmar", exc_info=True)
        return HttpResponse(status=503)  # o banco reenvia
    except Exception:  # noqa: BLE001
        logger.exception("Falha ao processar webhook de cobrança")
        return HttpResponse(status=500)
    return JsonResponse({"ok": True})


# --- Conciliação por extrato OFX (qualquer banco) ----------------------------------------

SESSAO_OFX = "conciliacao_ofx"


@login_required
def conciliacao(request):
    from datetime import date as _date

    from financeiro import conciliacao as conc

    _require(request, "financeiro.change_contareceber")
    if request.method == "POST" and request.FILES.get("ofx"):
        try:
            banco, creditos = conc.ler_ofx(request.FILES["ofx"].read())
        except conc.OFXErro as exc:
            messages.error(request, str(exc))
            return redirect("conciliacao")
        request.session[SESSAO_OFX] = {
            "banco": banco,
            "creditos": [{"fitid": c.fitid, "data": c.data.isoformat(), "valor": str(c.valor), "descricao": c.descricao} for c in creditos[:500]],
        }
        return redirect("conciliacao")

    dados = request.session.get(SESSAO_OFX)
    creditos = []
    if dados:
        creditos = [
            conc.Credito(fitid=c["fitid"], data=_date.fromisoformat(c["data"]), valor=Decimal(c["valor"]), descricao=c["descricao"])
            for c in dados["creditos"]
        ]
        conc.sugerir(dados["banco"], creditos)

    if request.method == "POST" and request.POST.get("acao") == "confirmar" and dados:
        baixadas = ignoradas = 0
        for indice, credito in enumerate(creditos):
            escolha = request.POST.get(f"parcela_{indice}", "")
            if credito.ja_conciliada or not escolha:
                continue
            if escolha == "ignorar":
                conc.ignorar(dados["banco"], credito, request.user)
                ignoradas += 1
            elif escolha.isdigit() and int(escolha) in {p.pk for p in credito.sugestoes}:
                if conc.conciliar(dados["banco"], credito, int(escolha), request.user):
                    baixadas += 1
        messages.success(request, f"{baixadas} parcela(s) baixada(s) pelo extrato; {ignoradas} crédito(s) marcado(s) como não sendo de cliente.")
        return redirect("conciliacao")
    if request.method == "POST" and request.POST.get("acao") == "limpar":
        request.session.pop(SESSAO_OFX, None)
        return redirect("conciliacao")

    pendentes = [c for c in creditos if not c.ja_conciliada]
    return render(
        request,
        "core/conciliacao.html",
        {
            "page_title": "Conciliação por extrato",
            "active_module": "recebiveis",
            "banco": dados["banco"] if dados else "",
            "creditos": creditos,
            "pendentes": len(pendentes),
            "com_sugestao": sum(1 for c in pendentes if c.sugestoes),
        },
    )


def _filtrar_cobrancas(request):
    qs = Cobranca.objects.select_related("conta_receber__conta")
    busca = (request.GET.get("q") or "").strip()[:100]
    status = request.GET.get("status", "")
    if busca:
        qs = qs.filter(Q(conta_receber__conta__nome__icontains=busca) | Q(id_externo__icontains=busca))
    if status in Cobranca.Status.values:
        qs = qs.filter(status=status)
    else:
        status = ""
    return qs, busca, status


@login_required
def cobrancas_relatorio(request, formato):
    _require(request, "financeiro.view_cobranca")
    qs, busca, status = _filtrar_cobrancas(request)
    total = qs.count()
    linhas = [
        [
            item.pk,
            item.conta_receber.conta.nome,
            item.get_forma_display() + (f" {item.parcelas_cartao}x" if item.parcelas_cartao > 1 else ""),
            item.vencimento,
            item.get_status_display(),
            item.pago_em,
            item.id_externo,
            item.valor,
            item.valor_pago,
            item.valor_liquido,
        ]
        for item in qs[: limite_de_linhas(formato)]
    ]
    filtros = []
    if status:
        filtros.append(f"Status: {Cobranca.Status(status).label}")
    if busca:
        filtros.append(f"Busca: {busca}")
    relatorio = Relatorio(
        titulo="Cobranças",
        colunas=[
            ("Nº", "text"), ("Cliente", "text"), ("Forma", "text"), ("Vencimento", "date"), ("Status", "text"),
            ("Pago em", "date"), ("ID no banco", "text"), ("Valor", "currency"), ("Valor pago", "currency"),
            ("Líquido recebido", "currency"),
        ],
        linhas=linhas, filtros=filtros, usuario=request.user, total_registros=total,
    )
    return resposta_relatorio(relatorio, formato)
