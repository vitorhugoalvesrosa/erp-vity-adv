"""Mercado Pago: Pix, boleto e link de pagamento (cartão parcelado ou o cliente escolhe), com webhook."""

import json
import secrets
from decimal import Decimal

from .base import BancoErro, Emissao, Provedor, Situacao, data_iso, link_https, somente_digitos

BASE = "https://api.mercadopago.com"
STATUS = {
    "approved": "paga", "authorized": "pendente", "pending": "pendente", "in_process": "pendente", "in_mediation": "pendente",
    "rejected": "pendente", "cancelled": "cancelada", "refunded": "estornada", "charged_back": "estornada",
}
METODO = {"pix": "pix", "bank_transfer": "pix", "ticket": "boleto", "credit_card": "cartao", "debit_card": "cartao"}


class MercadoPago(Provedor):
    codigo = "mercadopago"
    nome = "Mercado Pago"
    formas = {"boleto", "pix", "cartao", "livre"}
    max_parcelas = 12
    descricao = "Pix e boleto avulsos ou link de pagamento com cartão parcelado. Credenciais de teste começam com TEST-."
    campos = ("api_key",)
    exige_endereco = True  # só para boleto (validado na emissão)
    passos = (
        "Em mercadopago.com.br/developers → Suas integrações, crie uma aplicação (pagamentos on-line).",
        "Em Credenciais de produção (ou de teste), copie o Access Token e cole no campo “Chave de API”.",
        "O endereço do webhook vai em cada cobrança; opcionalmente cadastre a mesma URL em Webhooks → Pagamentos.",
    )

    def _api(self, metodo, caminho, dados=None, params=None, idempotencia=False):
        headers = {"Authorization": f"Bearer {self._segredo('api_key_encrypted')}"}
        if idempotencia:
            headers["X-Idempotency-Key"] = secrets.token_hex(16)
        return self._http(metodo, f"{BASE}{caminho}", json_body=dados, params=params, headers=headers)

    def testar(self):
        eu = self._api("GET", "/users/me")
        return f"Conectado ao Mercado Pago como {eu.get('nickname') or eu.get('email') or eu.get('id')}."

    def _pagador(self, conta, com_endereco=False):
        documento = somente_digitos(conta.documento)
        if len(documento) not in (11, 14):
            raise BancoErro(f"O cliente {conta.nome} precisa ter CPF ou CNPJ válido no cadastro.")
        if not conta.email:
            raise BancoErro("O Mercado Pago exige o e-mail do cliente. Complete no cadastro.")
        nome = conta.nome.split()
        pagador = {
            "email": conta.email, "first_name": nome[0][:50], "last_name": " ".join(nome[1:])[:50] or nome[0][:50],
            "identification": {"type": "CPF" if len(documento) == 11 else "CNPJ", "number": documento},
        }
        if com_endereco:
            self.validar_pagador(conta)
            pagador["address"] = {
                "zip_code": somente_digitos(conta.cep), "street_name": conta.endereco[:100], "street_number": "S/N",
                "neighborhood": conta.bairro[:60] or "Centro", "city": conta.cidade[:60], "federal_unit": conta.uf.upper()[:2],
            }
        return pagador

    def emitir(self, cobranca, *, webhook_url=""):
        conta = cobranca.conta_receber.conta
        expira = f"{cobranca.vencimento.isoformat()}T23:59:59.000-03:00"
        if cobranca.forma in ("pix", "boleto"):
            dados = {
                "transaction_amount": float(cobranca.valor), "description": cobranca.descricao,
                "payment_method_id": "pix" if cobranca.forma == "pix" else "bolbradesco",
                "external_reference": cobranca.referencia, "date_of_expiration": expira,
                "payer": self._pagador(conta, com_endereco=cobranca.forma == "boleto"),
            }
            if webhook_url:
                dados["notification_url"] = webhook_url
            pagamento = self._api("POST", "/v1/payments", dados, idempotencia=True)
            transacao = (pagamento.get("point_of_interaction") or {}).get("transaction_data") or {}
            detalhes = pagamento.get("transaction_details") or {}
            return Emissao(
                id_externo=str(pagamento.get("id") or "")[:60],
                link_pagamento=link_https(transacao.get("ticket_url") or detalhes.get("external_resource_url")),
                link_boleto=link_https(detalhes.get("external_resource_url")) if cobranca.forma == "boleto" else "",
                linha_digitavel=str(detalhes.get("digitable_line") or (pagamento.get("barcode") or {}).get("content") or "")[:120],
                pix_copia_cola=str(transacao.get("qr_code") or ""),
                pix_qrcode=str(transacao.get("qr_code_base64") or ""),
            )
        excluidos = [{"id": "ticket"}, {"id": "bank_transfer"}, {"id": "atm"}] if cobranca.forma == "cartao" else []
        preferencia = {
            "items": [{"title": cobranca.descricao[:250], "quantity": 1, "unit_price": float(cobranca.valor), "currency_id": "BRL"}],
            "external_reference": cobranca.referencia,
            "payer": {"email": conta.email, "name": conta.nome[:100]} if conta.email else {"name": conta.nome[:100]},
            "payment_methods": {"installments": max(1, cobranca.parcelas_cartao), "excluded_payment_types": excluidos},
            "expires": True, "expiration_date_to": expira,
        }
        if webhook_url:
            preferencia["notification_url"] = webhook_url
        criada = self._api("POST", "/checkout/preferences", preferencia)
        link = criada.get("init_point") if self.producao else (criada.get("sandbox_init_point") or criada.get("init_point"))
        return Emissao(id_externo=f"pref:{criada.get('id')}"[:60], link_pagamento=link_https(link))

    def _situacao(self, pagamento):
        status = STATUS.get(str(pagamento.get("status") or ""), "pendente")
        detalhes = pagamento.get("transaction_details") or {}
        liquido = detalhes.get("net_received_amount")
        return Situacao(
            status=status,
            valor_pago=Decimal(str(pagamento.get("transaction_amount"))) if pagamento.get("transaction_amount") is not None else None,
            valor_liquido=Decimal(str(liquido)) if liquido not in (None, 0) else None,
            pago_em=data_iso(pagamento.get("date_approved") or ""),
            metodo=METODO.get(str(pagamento.get("payment_type_id") or ""), "transferencia"),
        )

    def consultar(self, cobranca):
        if cobranca.id_externo.startswith("pref:"):
            encontrados = self._api("GET", "/v1/payments/search", params={
                "external_reference": cobranca.referencia, "sort": "date_created", "criteria": "desc",
            }).get("results") or []
            if not encontrados:
                return Situacao(status="pendente")
            aprovado = next((p for p in encontrados if p.get("status") == "approved"), None)
            return self._situacao(aprovado or encontrados[0])
        return self._situacao(self._api("GET", f"/v1/payments/{cobranca.id_externo}"))

    def cancelar(self, cobranca):
        if cobranca.id_externo.startswith("pref:"):
            self._api("PUT", f"/checkout/preferences/{cobranca.id_externo[5:]}", {"expires": True, "expiration_date_to": "2000-01-01T00:00:00.000-03:00"})
        else:
            self._api("PUT", f"/v1/payments/{cobranca.id_externo}", {"status": "cancelled"})

    def webhook(self, request, localizar):
        try:
            corpo = json.loads(request.body or b"{}")
        except ValueError:
            corpo = {}
        tipo = corpo.get("type") or corpo.get("topic") or request.GET.get("type") or request.GET.get("topic")
        pagamento_id = str(((corpo.get("data") or {}).get("id")) or request.GET.get("data.id") or request.GET.get("id") or "")
        if tipo != "payment" or not pagamento_id.isdigit():
            return []
        pagamento = self._api("GET", f"/v1/payments/{pagamento_id}")  # o aviso só traz o ID: os dados vêm da API
        cobranca = localizar(id_externo=pagamento_id, referencia=str(pagamento.get("external_reference") or ""))
        return [(cobranca, self._situacao(pagamento))] if cobranca else []
