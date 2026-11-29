"""Cobrança bancária: emissão de boleto/Pix/cartão e baixa automática das parcelas.

Hoje o provedor é o Asaas (API v3). A troca de provedor fica concentrada aqui: as telas e o
webhook só usam `emitir`, `atualizar`, `cancelar` e `processar_evento`.
"""

import json
import logging
import secrets
from datetime import date, timedelta
from decimal import Decimal
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone

from core.secure_storage import decrypt_text, encrypt_text

from .models import (
    ClienteCobranca,
    Cobranca,
    ConfiguracaoCobranca,
    ContaPagar,
    ContaReceber,
    Pagamento,
    TaxaCartao,
)

logger = logging.getLogger(__name__)

URLS = {
    ConfiguracaoCobranca.Ambiente.SANDBOX: "https://api-sandbox.asaas.com/v3",
    ConfiguracaoCobranca.Ambiente.PRODUCAO: "https://api.asaas.com/v3",
}
TIMEOUT = 30
FORMA_ASAAS = {
    Cobranca.Forma.BOLETO: "BOLETO",
    Cobranca.Forma.PIX: "PIX",
    Cobranca.Forma.CARTAO: "CREDIT_CARD",
    Cobranca.Forma.LIVRE: "UNDEFINED",
}
METODO_PAGAMENTO = {
    "BOLETO": Pagamento.MetodoPagamento.BOLETO,
    "PIX": Pagamento.MetodoPagamento.PIX,
    "CREDIT_CARD": Pagamento.MetodoPagamento.CARTAO,
    "DEBIT_CARD": Pagamento.MetodoPagamento.CARTAO,
}
STATUS_PAGO = {"RECEIVED", "CONFIRMED", "RECEIVED_IN_CASH"}
STATUS_ESTORNO = {"REFUNDED", "REFUND_REQUESTED", "REFUND_IN_PROGRESS", "CHARGEBACK_REQUESTED", "CHARGEBACK_DISPUTE"}


class CobrancaErro(Exception):
    pass


# --- Configuração ------------------------------------------------------------------------


def configuracao():
    return ConfiguracaoCobranca.objects.first()


def configuracao_ativa():
    config = configuracao()
    if not config or not config.ativa or not config.tem_chave:
        raise CobrancaErro(
            "A integração bancária não está configurada. Peça ao administrador para conectar a conta em "
            "Administração → Banco e cobranças."
        )
    return config


def salvar_chave(config, api_key):
    config.api_key_encrypted = encrypt_text(api_key)
    config.api_key_hint = api_key[-4:]
    if not config.webhook_token:
        config.webhook_token = secrets.token_urlsafe(32)


def garantir_webhook_token(config):
    if not config.webhook_token:
        config.webhook_token = secrets.token_urlsafe(32)
        config.save(update_fields=["webhook_token"])
    return config.webhook_token


# --- HTTP --------------------------------------------------------------------------------


def _chamar(config, metodo, caminho, dados=None, params=None):
    try:
        chave = decrypt_text(config.api_key_encrypted)
    except ImproperlyConfigured as exc:
        raise CobrancaErro(str(exc)) from exc
    url = f"{URLS[config.ambiente]}{caminho}"
    if params:
        url += f"?{urlencode(params)}"
    corpo = json.dumps(dados).encode() if dados is not None else None
    headers = {
        "access_token": chave,
        "Accept": "application/json",
        "User-Agent": "ERP-Vity-ADV/1.0",
    }
    if corpo is not None:
        headers["Content-Type"] = "application/json"
    try:
        with urlopen(Request(url, data=corpo, headers=headers, method=metodo), timeout=TIMEOUT) as resposta:
            texto = resposta.read()
    except HTTPError as exc:
        detalhe = ""
        try:
            erros = json.loads(exc.read() or b"{}").get("errors") or []
            detalhe = "; ".join(str(e.get("description") or e.get("code")) for e in erros if isinstance(e, dict))
        except (ValueError, AttributeError):
            pass
        if exc.code == 401:
            raise CobrancaErro("O banco recusou a chave de API. Confira a chave e o ambiente (testes ou produção).") from exc
        raise CobrancaErro(f"O banco respondeu com erro {exc.code}{': ' + detalhe if detalhe else ''}.") from exc
    except (URLError, TimeoutError, OSError, HTTPException) as exc:
        raise CobrancaErro(f"Não foi possível conectar ao banco ({type(exc).__name__}). Tente de novo.") from exc
    try:
        return json.loads(texto or b"{}")
    except ValueError as exc:
        raise CobrancaErro("O banco devolveu uma resposta inesperada.") from exc


def testar_conexao(config):
    try:
        saldo = _chamar(config, "GET", "/finance/balance")
    except CobrancaErro as exc:
        ok, mensagem = False, str(exc)
    else:
        ok = True
        mensagem = f"Conectado ao Asaas ({config.get_ambiente_display().lower()}). Saldo: R$ {saldo.get('balance', 0)}."
    config.ultimo_teste_em = timezone.now()
    config.ultimo_teste_ok = ok
    config.ultimo_teste_mensagem = mensagem[:500]
    config.save(update_fields=["ultimo_teste_em", "ultimo_teste_ok", "ultimo_teste_mensagem"])
    return ok, mensagem


# --- Taxas do cartão ---------------------------------------------------------------------


def taxa_cartao(parcelas):
    return TaxaCartao.objects.filter(parcelas=parcelas).first()


def simular_cartao(valor):
    """Para cada parcela cadastrada: valor da parcela, quanto o escritório recebe e o valor com repasse."""
    valor = Decimal(valor)
    linhas = []
    for taxa in TaxaCartao.objects.all():
        com_repasse = taxa.valor_com_repasse(valor)
        linhas.append(
            {
                "parcelas": taxa.parcelas,
                "percentual": taxa.percentual,
                "parcela": (valor / taxa.parcelas).quantize(Decimal("0.01")),
                "recebe": taxa.liquido(valor),
                "com_repasse": com_repasse,
                "parcela_com_repasse": (com_repasse / taxa.parcelas).quantize(Decimal("0.01")),
            }
        )
    return linhas


# --- Emissão -----------------------------------------------------------------------------


def _somente_digitos(valor):
    return "".join(ch for ch in str(valor or "") if ch.isdigit())


def _cliente_externo(config, conta):
    registro = ClienteCobranca.objects.filter(conta=conta, provedor=config.provedor, ambiente=config.ambiente).first()
    if registro:
        return registro.id_externo
    documento = _somente_digitos(conta.documento)
    if len(documento) not in (11, 14):
        raise CobrancaErro(f"O cliente {conta.nome} precisa ter CPF ou CNPJ válido no cadastro para receber cobrança.")
    existente = _chamar(config, "GET", "/customers", params={"cpfCnpj": documento, "limit": 1}).get("data") or []
    if existente:
        id_externo = existente[0]["id"]
    else:
        dados = {"name": conta.nome[:100], "cpfCnpj": documento, "externalReference": f"erp-conta-{conta.pk}"}
        if conta.email:
            dados["email"] = conta.email
        telefone = _somente_digitos(conta.telefone)
        if telefone:
            dados["mobilePhone"] = telefone[-11:]
        id_externo = _chamar(config, "POST", "/customers", dados)["id"]
    ClienteCobranca.objects.create(conta=conta, provedor=config.provedor, ambiente=config.ambiente, id_externo=id_externo)
    return id_externo


def valor_para_cobrar(conta_receber, forma, parcelas=1, repassar_taxa=False):
    valor = conta_receber.valor_parcela
    taxa = taxa_cartao(parcelas) if forma == Cobranca.Forma.CARTAO else None
    if forma == Cobranca.Forma.CARTAO and parcelas > 1 and taxa is None:
        raise CobrancaErro(f"Não há taxa cadastrada para {parcelas}x no cartão.")
    if taxa and repassar_taxa:
        valor = taxa.valor_com_repasse(valor)
    return valor, taxa


def emitir(conta_receber, forma, *, parcelas=1, repassar_taxa=False, usuario=None):
    """Cria a cobrança no banco e devolve o registro `Cobranca` já com links, linha digitável e Pix."""
    config = configuracao_ativa()
    if conta_receber.status_pagamento == ContaReceber.StatusPagamento.PAGO:
        raise CobrancaErro("Esta parcela já está paga.")
    if conta_receber.cobrancas.filter(status__in=[Cobranca.Status.PENDENTE, Cobranca.Status.VENCIDA]).exists():
        raise CobrancaErro("Já existe uma cobrança em aberto para esta parcela. Cancele-a antes de gerar outra.")
    parcelas = parcelas if forma == Cobranca.Forma.CARTAO else 1
    valor, taxa = valor_para_cobrar(conta_receber, forma, parcelas, repassar_taxa)
    hoje = timezone.localdate()
    vencimento = conta_receber.data_vencimento
    if vencimento < hoje:
        vencimento = hoje + timedelta(days=config.dias_vencimento_padrao)

    cobranca = Cobranca.objects.create(
        conta_receber=conta_receber, provedor=config.provedor, forma=forma, parcelas_cartao=parcelas, valor=valor,
        taxa_repassada=bool(taxa and repassar_taxa), taxa_percentual=taxa.percentual if taxa else None,
        vencimento=vencimento, criado_por=usuario,
    )
    try:
        cliente = _cliente_externo(config, conta_receber.conta)
        dados = {
            "customer": cliente,
            "billingType": FORMA_ASAAS[forma],
            "dueDate": vencimento.isoformat(),
            "description": f"Parcela de {conta_receber.data_vencimento:%d/%m/%Y} — pedido {conta_receber.pedido_venda_id}"[:500],
            "externalReference": cobranca.referencia,
        }
        if parcelas > 1:
            dados["installmentCount"] = parcelas
            dados["totalValue"] = float(valor)
        else:
            dados["value"] = float(valor)
        if forma != Cobranca.Forma.CARTAO:
            dados["fine"] = {"value": float(config.multa_percentual)}
            dados["interest"] = {"value": float(config.juros_mensal)}
        pagamento = _chamar(config, "POST", "/payments", dados)
    except CobrancaErro as exc:
        cobranca.status = Cobranca.Status.ERRO
        cobranca.mensagem = str(exc)[:500]
        cobranca.save(update_fields=["status", "mensagem", "atualizado_em"])
        raise
    _aplicar_dados(cobranca, pagamento)
    _buscar_detalhes(config, cobranca)
    cobranca.save()
    return cobranca


def _buscar_detalhes(config, cobranca):
    """Linha digitável do boleto e Pix copia e cola (falhas aqui não invalidam a cobrança)."""
    if cobranca.forma in (Cobranca.Forma.BOLETO, Cobranca.Forma.LIVRE):
        try:
            cobranca.linha_digitavel = (
                _chamar(config, "GET", f"/payments/{cobranca.id_externo}/identificationField").get("identificationField") or ""
            )[:120]
        except CobrancaErro as exc:
            logger.info("Linha digitável indisponível para %s: %s", cobranca.id_externo, exc)
    if cobranca.forma in (Cobranca.Forma.PIX, Cobranca.Forma.LIVRE):
        try:
            pix = _chamar(config, "GET", f"/payments/{cobranca.id_externo}/pixQrCode")
            cobranca.pix_copia_cola = pix.get("payload") or ""
            cobranca.pix_qrcode = pix.get("encodedImage") or ""
        except CobrancaErro as exc:
            logger.info("Pix indisponível para %s: %s", cobranca.id_externo, exc)


def _aplicar_dados(cobranca, pagamento):
    cobranca.id_externo = cobranca.id_externo or str(pagamento.get("id") or "")[:60]
    for campo, chave in (("link_pagamento", "invoiceUrl"), ("link_boleto", "bankSlipUrl")):
        link = str(pagamento.get(chave) or "")
        if link.startswith("https://"):
            setattr(cobranca, campo, link[:500])


# --- Baixa automática --------------------------------------------------------------------


def _data(texto):
    try:
        return date.fromisoformat(str(texto)[:10])
    except ValueError:
        return None


@transaction.atomic
def aplicar_status(cobranca, pagamento):
    """Atualiza a cobrança e a parcela conforme o status do pagamento no banco. Idempotente."""
    cobranca = Cobranca.objects.select_for_update().select_related("conta_receber").get(pk=cobranca.pk)
    _aplicar_dados(cobranca, pagamento)
    status_banco = str(pagamento.get("status") or "").upper()
    parcela = cobranca.conta_receber
    if pagamento.get("deleted"):
        novo = Cobranca.Status.CANCELADA
    elif status_banco in STATUS_PAGO:
        novo = Cobranca.Status.PAGA
    elif status_banco in STATUS_ESTORNO:
        novo = Cobranca.Status.ESTORNADA
    elif status_banco == "OVERDUE":
        novo = Cobranca.Status.VENCIDA
    elif status_banco == "PENDING":
        novo = Cobranca.Status.PENDENTE
    else:
        novo = cobranca.status

    if novo == Cobranca.Status.PAGA and cobranca.status != Cobranca.Status.PAGA:
        pago_em = _data(pagamento.get("clientPaymentDate") or pagamento.get("paymentDate") or "") or timezone.localdate()
        valor_pago = cobranca.valor if cobranca.parcelas_cartao > 1 else Decimal(str(pagamento.get("value") or cobranca.valor))
        liquido = pagamento.get("netValue")
        cobranca.pago_em = pago_em
        cobranca.valor_pago = valor_pago
        if liquido is not None and cobranca.parcelas_cartao == 1:
            cobranca.valor_liquido = Decimal(str(liquido))
        cobranca.pagamento = Pagamento.objects.create(
            conta_receber=parcela, valor=valor_pago, data_pagamento=pago_em,
            metodo_pagamento=METODO_PAGAMENTO.get(str(pagamento.get("billingType") or "").upper(), Pagamento.MetodoPagamento.TRANSFERENCIA),
        )
        if cobranca.valor_liquido is not None and cobranca.valor_liquido < valor_pago:
            ContaPagar.objects.create(
                descricao=f"Tarifa da cobrança #{cobranca.pk} — {parcela.conta.nome}"[:255],
                favorecido="Asaas", categoria=ContaPagar.Categoria.TARIFAS, valor=valor_pago - cobranca.valor_liquido,
                data_vencimento=pago_em, status=ContaPagar.Status.PAGO, data_pagamento=pago_em,
                forma_pagamento=ContaPagar.FormaPagamento.DEBITO_AUTOMATICO, cliente=parcela.conta,
                observacoes="Lançada automaticamente: descontada pelo banco no recebimento.",
            )
        parcela.status_pagamento = ContaReceber.StatusPagamento.PAGO
        parcela.save()  # dispara as comissões dos parceiros
        cobranca.mensagem = f"Pagamento confirmado pelo banco em {pago_em:%d/%m/%Y}."
    elif novo in (Cobranca.Status.ESTORNADA, Cobranca.Status.CANCELADA) and cobranca.status == Cobranca.Status.PAGA:
        if cobranca.pagamento_id:
            Pagamento.objects.filter(pk=cobranca.pagamento_id).delete()
            cobranca.pagamento = None
        parcela.status_pagamento = (
            ContaReceber.StatusPagamento.ATRASADO if parcela.data_vencimento < timezone.localdate()
            else ContaReceber.StatusPagamento.PENDENTE
        )
        parcela.save()
        cobranca.mensagem = "Pagamento estornado no banco: a parcela voltou para em aberto."
    elif novo == Cobranca.Status.VENCIDA and parcela.status_pagamento == ContaReceber.StatusPagamento.PENDENTE:
        parcela.status_pagamento = ContaReceber.StatusPagamento.ATRASADO
        parcela.save()
    cobranca.status = novo
    cobranca.save()
    return cobranca


def atualizar(cobranca):
    """Consulta o banco e aplica o status atual (baixa manual sob demanda ou pela rotina agendada)."""
    config = configuracao_ativa()
    if not cobranca.id_externo:
        raise CobrancaErro("Esta cobrança não chegou a ser criada no banco.")
    pagamento = _chamar(config, "GET", f"/payments/{cobranca.id_externo}")
    return aplicar_status(cobranca, pagamento)


def cancelar(cobranca):
    config = configuracao_ativa()
    if cobranca.status == Cobranca.Status.PAGA:
        raise CobrancaErro("Cobrança paga não pode ser cancelada; faça o estorno no banco.")
    if cobranca.id_externo:
        _chamar(config, "DELETE", f"/payments/{cobranca.id_externo}")
    cobranca.status = Cobranca.Status.CANCELADA
    cobranca.mensagem = "Cancelada pelo ERP."
    cobranca.save(update_fields=["status", "mensagem", "atualizado_em"])
    return cobranca


def _cobranca_do_pagamento(pagamento):
    id_externo = str(pagamento.get("id") or "")
    cobranca = Cobranca.objects.filter(id_externo=id_externo).first() if id_externo else None
    if cobranca:
        return cobranca
    # Parcelas do cartão chegam com IDs próprios, mas mantêm a referência externa da cobrança.
    referencia = str(pagamento.get("externalReference") or "")
    if referencia.startswith("erp-cr-") and "-cob-" in referencia:
        pk = referencia.rsplit("-cob-", 1)[1]
        if pk.isdigit():
            return Cobranca.objects.filter(pk=int(pk)).first()
    return None


def processar_evento(evento):
    """Webhook do banco. Devolve a cobrança atualizada ou None se o evento não for de uma cobrança do ERP."""
    pagamento = evento.get("payment") if isinstance(evento, dict) else None
    if not isinstance(pagamento, dict):
        return None
    cobranca = _cobranca_do_pagamento(pagamento)
    if cobranca is None:
        return None
    if str(evento.get("event") or "") == "PAYMENT_DELETED":
        pagamento = {**pagamento, "deleted": True}
    return aplicar_status(cobranca, pagamento)


def sincronizar_abertas(limite=200):
    """Rotina de segurança: consulta no banco as cobranças em aberto (caso algum webhook se perca)."""
    resultado = {"verificadas": 0, "pagas": 0, "erros": 0}
    for cobranca in Cobranca.objects.filter(status__in=[Cobranca.Status.PENDENTE, Cobranca.Status.VENCIDA]).exclude(id_externo="")[:limite]:
        resultado["verificadas"] += 1
        try:
            if atualizar(cobranca).status == Cobranca.Status.PAGA:
                resultado["pagas"] += 1
        except CobrancaErro:
            resultado["erros"] += 1
    return resultado
