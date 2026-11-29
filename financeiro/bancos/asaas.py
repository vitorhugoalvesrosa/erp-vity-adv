"""Asaas (API v3): boleto, Pix e cartão (inclusive parcelado), com webhook."""

import json
from decimal import Decimal

from .base import BancoErro, Emissao, Provedor, Situacao, data_iso, link_https, somente_digitos

URLS = {"sandbox": "https://api-sandbox.asaas.com/v3", "producao": "https://api.asaas.com/v3"}
FORMA = {"boleto": "BOLETO", "pix": "PIX", "cartao": "CREDIT_CARD", "livre": "UNDEFINED"}
METODO = {"BOLETO": "boleto", "PIX": "pix", "CREDIT_CARD": "cartao", "DEBIT_CARD": "cartao"}
PAGO = {"RECEIVED", "CONFIRMED", "RECEIVED_IN_CASH"}
ESTORNO = {"REFUNDED", "REFUND_REQUESTED", "REFUND_IN_PROGRESS", "CHARGEBACK_REQUESTED", "CHARGEBACK_DISPUTE"}


class Asaas(Provedor):
    codigo = "asaas"
    nome = "Asaas"
    formas = {"boleto", "pix", "cartao", "livre"}
    max_parcelas = 21
    descricao = "Conta digital de cobrança: boleto, Pix e cartão parcelado no mesmo link. Tarifa por cobrança recebida."
    campos = ("api_key",)
    passos = (
        "Crie a conta em asaas.com (para testar: sandbox.asaas.com e ambiente “Testes”).",
        "Em Integrações → Chaves de API, gere a chave e cole no campo “Chave de API”.",
        "Em Integrações → Webhooks, crie um webhook de Cobranças com a URL e o token mostrados aqui (versão v3).",
    )

    def _api(self, metodo, caminho, dados=None, params=None):
        return self._http(
            metodo, f"{URLS[self.config.ambiente]}{caminho}", json_body=dados, params=params,
            headers={"access_token": self._segredo("api_key_encrypted")},
        )

    def _detalhe_erro(self, dados):
        erros = dados.get("errors") if isinstance(dados, dict) else None
        if erros:
            return "; ".join(str(e.get("description") or e.get("code")) for e in erros if isinstance(e, dict))
        return super()._detalhe_erro(dados)

    def testar(self):
        saldo = self._api("GET", "/finance/balance")
        return f"Conectado ao Asaas. Saldo: R$ {saldo.get('balance', 0)}."

    def _cliente(self, conta):
        from financeiro.models import ClienteCobranca

        registro = ClienteCobranca.objects.filter(conta=conta, configuracao=self.config).first()
        if registro:
            return registro.id_externo
        documento = self.validar_pagador(conta)
        existente = self._api("GET", "/customers", params={"cpfCnpj": documento, "limit": 1}).get("data") or []
        if existente:
            id_externo = existente[0]["id"]
        else:
            dados = {"name": conta.nome[:100], "cpfCnpj": documento, "externalReference": f"erp-conta-{conta.pk}"}
            if conta.email:
                dados["email"] = conta.email
            if somente_digitos(conta.telefone):
                dados["mobilePhone"] = somente_digitos(conta.telefone)[-11:]
            id_externo = self._api("POST", "/customers", dados)["id"]
        ClienteCobranca.objects.create(conta=conta, configuracao=self.config, id_externo=id_externo)
        return id_externo

    def emitir(self, cobranca, *, webhook_url=""):
        parcela = cobranca.conta_receber
        dados = {
            "customer": self._cliente(parcela.conta),
            "billingType": FORMA[cobranca.forma],
            "dueDate": cobranca.vencimento.isoformat(),
            "description": cobranca.descricao,
            "externalReference": cobranca.referencia,
        }
        if cobranca.parcelas_cartao > 1:
            dados["installmentCount"] = cobranca.parcelas_cartao
            dados["totalValue"] = float(cobranca.valor)
        else:
            dados["value"] = float(cobranca.valor)
        if cobranca.forma != "cartao":
            dados["fine"] = {"value": float(self.config.multa_percentual)}
            dados["interest"] = {"value": float(self.config.juros_mensal)}
        pagamento = self._api("POST", "/payments", dados)
        emissao = Emissao(
            id_externo=str(pagamento.get("id") or "")[:60],
            link_pagamento=link_https(pagamento.get("invoiceUrl")),
            link_boleto=link_https(pagamento.get("bankSlipUrl")),
        )
        if cobranca.forma in ("boleto", "livre"):
            try:
                emissao.linha_digitavel = (self._api("GET", f"/payments/{emissao.id_externo}/identificationField").get("identificationField") or "")[:120]
            except BancoErro:
                pass
        if cobranca.forma in ("pix", "livre"):
            try:
                pix = self._api("GET", f"/payments/{emissao.id_externo}/pixQrCode")
                emissao.pix_copia_cola, emissao.pix_qrcode = pix.get("payload") or "", pix.get("encodedImage") or ""
            except BancoErro:
                pass
        return emissao

    def _situacao(self, pagamento, cobranca):
        status = str(pagamento.get("status") or "").upper()
        if pagamento.get("deleted"):
            novo = "cancelada"
        elif status in PAGO:
            novo = "paga"
        elif status in ESTORNO:
            novo = "estornada"
        elif status == "OVERDUE":
            novo = "vencida"
        else:
            novo = "pendente"
        liquido = pagamento.get("netValue")
        parcelado = cobranca.parcelas_cartao > 1
        return Situacao(
            status=novo,
            valor_pago=cobranca.valor if parcelado else Decimal(str(pagamento.get("value") or cobranca.valor)),
            valor_liquido=None if (liquido is None or parcelado) else Decimal(str(liquido)),
            pago_em=data_iso(pagamento.get("clientPaymentDate") or pagamento.get("paymentDate") or ""),
            metodo=METODO.get(str(pagamento.get("billingType") or "").upper(), "transferencia"),
            emissao={"link_pagamento": link_https(pagamento.get("invoiceUrl")), "link_boleto": link_https(pagamento.get("bankSlipUrl"))},
        )

    def consultar(self, cobranca):
        return self._situacao(self._api("GET", f"/payments/{cobranca.id_externo}"), cobranca)

    def cancelar(self, cobranca):
        self._api("DELETE", f"/payments/{cobranca.id_externo}")

    def webhook(self, request, localizar):
        try:
            evento = json.loads(request.body or b"{}")
        except ValueError:
            return []
        pagamento = evento.get("payment") if isinstance(evento, dict) else None
        if not isinstance(pagamento, dict):
            return []
        cobranca = localizar(id_externo=str(pagamento.get("id") or ""), referencia=str(pagamento.get("externalReference") or ""))
        if not cobranca:
            return []
        if evento.get("event") == "PAYMENT_DELETED":
            pagamento = {**pagamento, "deleted": True}
        return [(cobranca, self._situacao(pagamento, cobranca))]
