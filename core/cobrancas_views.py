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
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from financeiro import cobranca as servico
from financeiro.models import Cobranca, ConfiguracaoCobranca, ContaReceber, TaxaCartao

from .configuration_forms import ConfiguracaoCobrancaForm
from .forms import CobrancaForm

logger = logging.getLogger(__name__)


def _require(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


# --- Configuração (administrador) --------------------------------------------------------


@login_required
def banco_configuracao(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    config = servico.configuracao()
    if request.method == "POST" and request.POST.get("action") == "test":
        if not config or not config.tem_chave:
            messages.error(request, "Salve a chave de API antes de testar.")
        else:
            ok, mensagem = servico.testar_conexao(config)
            (messages.success if ok else messages.error)(request, mensagem)
        return redirect("banco-configuracao")
    if request.method == "POST" and request.POST.get("action") == "novo-token" and config:
        config.webhook_token = secrets.token_urlsafe(32)
        config.save(update_fields=["webhook_token"])
        messages.warning(request, "Novo token gerado. Atualize o token do webhook no painel do Asaas.")
        return redirect("banco-configuracao")
    form = ConfiguracaoCobrancaForm(request.POST if request.method == "POST" else None, instance=config)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Conta bancária salva. Use “Testar conexão” e configure o webhook no Asaas.")
        return redirect("banco-configuracao")
    return render(
        request,
        "core/settings/banco_configuracao.html",
        {
            "page_title": "Banco e cobranças",
            "active_module": "administration",
            "form": form,
            "config": config,
            "webhook_url": request.build_absolute_uri(reverse("cobranca-webhook")),
        },
    )


@login_required
@require_POST
def banco_configuracao_remover(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    ConfiguracaoCobranca.objects.all().delete()
    messages.success(request, "Conta bancária desconectada e chave removida do banco de dados.")
    return redirect("banco-configuracao")


# --- Emissão e acompanhamento ------------------------------------------------------------


@login_required
def cobranca_nova(request, conta_receber_pk):
    _require(request, "financeiro.add_cobranca")
    parcela = get_object_or_404(ContaReceber.objects.select_related("conta", "pedido_venda"), pk=conta_receber_pk)
    form = CobrancaForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            cobranca = servico.emitir(
                parcela, form.cleaned_data["forma"], parcelas=form.cleaned_data["parcelas"],
                repassar_taxa=form.cleaned_data["repassar_taxa"], usuario=request.user,
            )
        except servico.CobrancaErro as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Cobrança gerada no banco. Envie o link ao cliente; a baixa é automática.")
            return redirect("cobranca-detalhe", pk=cobranca.pk)
    config = servico.configuracao()
    return render(
        request,
        "core/cobranca_nova.html",
        {
            "page_title": "Gerar cobrança",
            "active_module": "recebiveis",
            "parcela": parcela,
            "form": form,
            "simulacao": servico.simular_cartao(parcela.valor_parcela),
            "configurada": bool(config and config.ativa and config.tem_chave),
            "config": config,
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
    qs = Cobranca.objects.select_related("conta_receber__conta")
    busca = (request.GET.get("q") or "").strip()[:100]
    status = request.GET.get("status", "")
    if busca:
        qs = qs.filter(Q(conta_receber__conta__nome__icontains=busca) | Q(id_externo__icontains=busca))
    if status in Cobranca.Status.values:
        qs = qs.filter(status=status)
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
            "configurada": bool((c := servico.configuracao()) and c.ativa and c.tem_chave),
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


# --- Webhook (o banco avisa o pagamento) -------------------------------------------------


@csrf_exempt
@require_POST
def cobranca_webhook(request):
    config = servico.configuracao()
    token = request.headers.get("asaas-access-token", "")
    if not config or not config.webhook_token or not secrets.compare_digest(token, config.webhook_token):
        logger.warning("Webhook de cobrança recusado: token inválido.")
        return HttpResponse(status=401)
    try:
        evento = json.loads(request.body or b"{}")
    except ValueError:
        return HttpResponse(status=400)
    try:
        servico.processar_evento(evento)
    except Exception:  # noqa: BLE001 - o banco reenvia; registrar e responder 500 para nova tentativa
        logger.exception("Falha ao processar webhook de cobrança")
        return HttpResponse(status=500)
    return JsonResponse({"ok": True})
