"""Banco Inter (API Cobrança v3): boleto com Pix (“bolepix”), com webhook. Exige certificado da aplicação (mTLS)."""

import base64
import json
from decimal import Decimal

from django.core.cache import cache

from .base import BancoErro, ComCertificado, Emissao, Provedor, Situacao, data_iso, somente_digitos

URLS = {"sandbox": "https://cdpj-sandbox.partners.uatinter.co", "producao": "https://cdpj.partners.bancointer.com.br"}
ESCOPOS = "boleto-cobranca.read boleto-cobranca.write"
SITUACAO = {
    "RECEBIDO": "paga", "MARCADO_RECEBIDO": "paga", "A_RECEBER": "pendente", "EM_PROCESSAMENTO": "pendente",
    "ATRASADO": "vencida", "CANCELADO": "cancelada", "EXPIRADO": "cancelada", "FALHA_EMISSAO": "erro",
}


class Inter(ComCertificado, Provedor):
    codigo = "inter"
    nome = "Banco Inter"
    formas = {"boleto", "pix", "livre"}
    descricao = "Conta PJ do Inter: boleto com QR Code Pix no mesmo documento, sem cartão. Exige certificado da aplicação."
    campos = ("client_id", "client_secret", "certificado", "chave_privada", "conta_corrente")
    exige_endereco = True
    gera_pdf = True
    passos = (
        "No Internet Banking PJ do Inter: Soluções para sua empresa → Nova integração → API Cobrança (Boleto com Pix).",
        "Marque as permissões de leitura e escrita de boletos e baixe o arquivo com o certificado (.crt) e a chave (.key).",
        "Cole o Client ID e o Client Secret e envie o .crt e o .key aqui. Depois clique em “Registrar webhook no banco”.",
    )

    @property
    def base(self):
        return URLS[self.config.ambiente]

    def _token(self):
        chave = f"banco-token-{self.config.pk}-{int(self.config.atualizado_em.timestamp())}"
        token = cache.get(chave)
        if token:
            return token
        dados = self._http("POST", f"{self.base}/oauth/v2/token", form={
            "client_id": self.config.client_id, "client_secret": self._segredo("client_secret_encrypted"),
            "grant_type": "client_credentials", "scope": ESCOPOS,
        })
        token = dados.get("access_token")
        if not token:
            raise BancoErro("O Banco Inter não devolveu o token de acesso.")
        cache.set(chave, token, max(60, int(dados.get("expires_in") or 3600) - 120))
        return token

    def _api(self, metodo, caminho, dados=None, bruto=False):
        headers = {"Authorization": f"Bearer {self._token()}"}
        if self.config.conta_corrente:
            headers["x-conta-corrente"] = somente_digitos(self.config.conta_corrente)
        return self._http(metodo, f"{self.base}{caminho}", json_body=dados, headers=headers, bruto=bruto)

    def _detalhe_erro(self, dados):
        if isinstance(dados, dict) and dados.get("violacoes"):
            return "; ".join(f"{v.get('propriedade', '')}: {v.get('razao', '')}" for v in dados["violacoes"] if isinstance(v, dict))
        return super()._detalhe_erro(dados)

    def testar(self):
        self._token()
        return "Conectado ao Banco Inter (token emitido com o certificado da aplicação)."

    def emitir(self, cobranca, *, webhook_url=""):
        conta = cobranca.conta_receber.conta
        documento = self.validar_pagador(conta)
        telefone = somente_digitos(conta.telefone)
        pagador = {
            "cpfCnpj": documento, "tipoPessoa": "FISICA" if len(documento) == 11 else "JURIDICA",
            "nome": conta.nome[:100], "endereco": conta.endereco[:100], "bairro": conta.bairro[:60],
            "cidade": conta.cidade[:60], "uf": conta.uf.upper()[:2], "cep": somente_digitos(conta.cep)[:8],
        }
        if conta.email:
            pagador["email"] = conta.email[:50]
        if len(telefone) >= 10:
            telefone = telefone[-11:]
            pagador["ddd"], pagador["telefone"] = telefone[:2], telefone[2:]
        dados = {
            "seuNumero": f"ERP{cobranca.pk}"[:15],
            "valorNominal": float(cobranca.valor),
            "dataVencimento": cobranca.vencimento.isoformat(),
            "numDiasAgenda": 60,
            "pagador": pagador,
            "mensagem": {"linha1": cobranca.descricao[:78]},
        }
        if self.config.multa_percentual:
            dados["multa"] = {"codigo": "PERCENTUAL", "taxa": float(self.config.multa_percentual)}
        if self.config.juros_mensal:
            dados["mora"] = {"codigo": "TAXAMENSAL", "taxa": float(self.config.juros_mensal)}
        resposta = self._api("POST", "/cobranca/v3/cobrancas", dados)
        codigo = str(resposta.get("codigoSolicitacao") or "")
        if not codigo:
            raise BancoErro("O Banco Inter não devolveu o código da cobrança.")
        emissao = Emissao(id_externo=codigo[:60])
        try:
            emissao.__dict__.update(self.consultar_dados(codigo)[1])
        except BancoErro:
            pass  # o boleto pode levar alguns segundos para ficar pronto; “Consultar no banco” completa
        return emissao

    def consultar_dados(self, codigo):
        dados = self._api("GET", f"/cobranca/v3/cobrancas/{codigo}")
        boleto, pix = dados.get("boleto") or {}, dados.get("pix") or {}
        campos = {}
        if boleto.get("linhaDigitavel"):
            campos["linha_digitavel"] = str(boleto["linhaDigitavel"])[:120]
        if pix.get("pixCopiaECola"):
            campos["pix_copia_cola"] = str(pix["pixCopiaECola"])
        return dados.get("cobranca") or {}, campos

    def _situacao(self, item, campos=None):
        situacao = SITUACAO.get(str(item.get("situacao") or "").upper(), "pendente")
        recebido = item.get("valorTotalRecebido")
        origem = str(item.get("origemRecebimento") or "").upper()
        return Situacao(
            status=situacao,
            valor_pago=Decimal(str(recebido)) if recebido not in (None, "") else None,
            pago_em=data_iso(item.get("dataSituacao") or item.get("dataHoraSituacao") or ""),
            metodo="pix" if origem == "PIX" else "boleto",
            emissao=campos or {},
        )

    def consultar(self, cobranca):
        item, campos = self.consultar_dados(cobranca.id_externo)
        return self._situacao(item, campos)

    def cancelar(self, cobranca):
        self._api("POST", f"/cobranca/v3/cobrancas/{cobranca.id_externo}/cancelar", {"motivoCancelamento": "Cancelada pelo ERP"}, bruto=True)

    def pdf(self, cobranca):
        dados = self._api("GET", f"/cobranca/v3/cobrancas/{cobranca.id_externo}/pdf")
        try:
            return base64.b64decode(dados.get("pdf") or "")
        except (ValueError, TypeError) as exc:
            raise BancoErro("O Banco Inter devolveu um PDF inválido.") from exc

    def webhook(self, request, localizar):
        try:
            itens = json.loads(request.body or b"[]")
        except ValueError:
            return []
        itens = itens if isinstance(itens, list) else [itens]
        resultado = []
        for item in itens:
            if not isinstance(item, dict):
                continue
            cobranca = localizar(id_externo=str(item.get("codigoSolicitacao") or ""), referencia="")
            if cobranca:
                resultado.append((cobranca, None))  # o aviso do Inter não é assinado: confirma na API
        return resultado

    def registrar_webhook(self, url):
        self._api("PUT", "/cobranca/v3/cobrancas/webhook", {"webhookUrl": url}, bruto=True)
        return "Webhook registrado no Banco Inter."
