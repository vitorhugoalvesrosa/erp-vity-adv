"""Efí (antiga Gerencianet), API de Cobranças: boleto com Pix (bolix) e link de pagamento com cartão."""

import base64
from decimal import Decimal

from django.core.cache import cache

from .base import BancoErro, Emissao, Provedor, Situacao, data_iso, link_https, somente_digitos

URLS = {"sandbox": "https://cobrancas-h.api.efipay.com.br", "producao": "https://cobrancas.api.efipay.com.br"}
STATUS = {
    "paid": "paga", "settled": "paga", "identified": "paga", "approved": "pendente", "waiting": "pendente",
    "new": "pendente", "link": "pendente", "unpaid": "vencida", "canceled": "cancelada", "expired": "cancelada",
    "refunded": "estornada", "contested": "estornada",
}


class Efi(Provedor):
    codigo = "efi"
    nome = "Efí"
    formas = {"boleto", "pix", "cartao", "livre"}
    max_parcelas = 12
    descricao = "Boleto com QR Code Pix (bolix) e link de pagamento com cartão. Credenciais da API de Cobranças (sem certificado)."
    campos = ("client_id", "client_secret")
    passos = (
        "No app/site da Efí: API → Aplicações → Criar aplicação, com o escopo “API de Emissões” (Cobranças).",
        "Copie o Client ID e o Client Secret (de produção ou de homologação, conforme o ambiente).",
        "O endereço do webhook vai em cada cobrança (notification_url); não é preciso cadastrar no painel.",
    )

    @property
    def base(self):
        return URLS[self.config.ambiente]

    def _token(self):
        chave = f"banco-token-{self.config.pk}-{int(self.config.atualizado_em.timestamp())}"
        token = cache.get(chave)
        if token:
            return token
        basico = base64.b64encode(f"{self.config.client_id}:{self._segredo('client_secret_encrypted')}".encode()).decode()
        dados = self._http("POST", f"{self.base}/v1/authorize", json_body={"grant_type": "client_credentials"},
                           headers={"Authorization": f"Basic {basico}"})
        token = dados.get("access_token")
        if not token:
            raise BancoErro("A Efí não devolveu o token de acesso.")
        cache.set(chave, token, max(60, int(dados.get("expires_in") or 600) - 60))
        return token

    def _api(self, metodo, caminho, dados=None):
        resposta = self._http(metodo, f"{self.base}{caminho}", json_body=dados, headers={"Authorization": f"Bearer {self._token()}"})
        return resposta.get("data", resposta) if isinstance(resposta, dict) else resposta

    def _detalhe_erro(self, dados):
        if isinstance(dados, dict) and dados.get("error_description"):
            descricao = dados["error_description"]
            return str(descricao.get("message") if isinstance(descricao, dict) else descricao)[:300]
        return super()._detalhe_erro(dados)

    def testar(self):
        self._token()
        return "Conectado à Efí (token emitido)."

    def _cliente(self, conta):
        documento = self.validar_pagador(conta)
        cliente = {"name": conta.nome[:255]} if len(documento) == 11 else {"juridical_person": {"corporate_name": conta.nome[:255], "cnpj": documento}}
        if len(documento) == 11:
            cliente["cpf"] = documento
        if conta.email:
            cliente["email"] = conta.email
        telefone = somente_digitos(conta.telefone)
        if 10 <= len(telefone[-11:]) <= 11:
            cliente["phone_number"] = telefone[-11:]
        return cliente

    def emitir(self, cobranca, *, webhook_url=""):
        itens = [{"name": cobranca.descricao[:255], "value": int(cobranca.valor * 100), "amount": 1}]
        metadados = {"custom_id": cobranca.referencia[:255]}
        if webhook_url:
            metadados["notification_url"] = webhook_url
        if cobranca.forma == "cartao":
            dados = self._api("POST", "/v1/charge/one-step/link", {
                "items": itens, "metadata": metadados,
                "settings": {"payment_method": "credit_card", "expire_at": cobranca.vencimento.isoformat(), "request_delivery_address": False},
            })
            return Emissao(id_externo=str(dados.get("charge_id") or "")[:60], link_pagamento=link_https(dados.get("payment_url")))
        dados = self._api("POST", "/v1/charge/one-step", {
            "items": itens, "metadata": metadados,
            "payment": {"banking_billet": {
                "expire_at": cobranca.vencimento.isoformat(), "customer": self._cliente(cobranca.conta_receber.conta),
                "configurations": {"fine": int(self.config.multa_percentual * 100), "interest": int(self.config.juros_mensal * 1000 / 30)},
            }},
        })
        pix = dados.get("pix") or {}
        imagem = str(pix.get("qrcode_image") or "")
        return Emissao(
            id_externo=str(dados.get("charge_id") or "")[:60],
            link_pagamento=link_https(dados.get("link")),
            link_boleto=link_https(dados.get("billet_link") or (dados.get("pdf") or {}).get("charge")),
            linha_digitavel=str(dados.get("barcode") or "")[:120],
            pix_copia_cola=str(pix.get("qrcode") or ""),
            pix_qrcode=imagem.split(",", 1)[1] if imagem.startswith("data:image/png;base64,") else "",
        )

    def consultar(self, cobranca):
        dados = self._api("GET", f"/v1/charge/{cobranca.id_externo}")
        status = STATUS.get(str(dados.get("status") or ""), "pendente")
        pago = dados.get("paid_value") or dados.get("total")
        historico = dados.get("history") or []
        data_pagamento = next((h.get("created_at") for h in reversed(historico) if "pag" in str(h.get("message", "")).lower()), "")
        metodo = str((dados.get("payment") or {}).get("method") or "")
        return Situacao(
            status=status,
            valor_pago=Decimal(pago) / 100 if pago else None,
            pago_em=data_iso(data_pagamento),
            metodo="cartao" if metodo == "credit_card" else "boleto",
        )

    def cancelar(self, cobranca):
        self._api("PUT", f"/v1/charge/{cobranca.id_externo}/cancel")

    def webhook(self, request, localizar):
        token = (request.POST.get("notification") or "").strip()
        if not token or len(token) > 200:
            return []
        eventos = self._api("GET", f"/v1/notification/{token}") or []  # o aviso só traz um token: os dados vêm da API
        resultado, vistos = [], set()
        for evento in eventos if isinstance(eventos, list) else []:
            charge_id = str((evento.get("identifiers") or {}).get("charge_id") or "")
            if not charge_id or charge_id in vistos:
                continue
            vistos.add(charge_id)
            cobranca = localizar(id_externo=charge_id, referencia=str(evento.get("custom_id") or ""))
            if cobranca:
                resultado.append((cobranca, None))
        return resultado
