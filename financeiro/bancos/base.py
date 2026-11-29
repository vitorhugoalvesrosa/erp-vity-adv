"""Base comum dos bancos/plataformas de cobrança.

Cada provedor traduz a API do banco para dois formatos simples: `Emissao` (o que mandar ao
cliente) e `Situacao` (como está o pagamento). A baixa na parcela é feita em financeiro/cobranca.py,
igual para todos os bancos.
"""

import json
import os
import ssl
import tempfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.core.exceptions import ImproperlyConfigured

from core.secure_storage import decrypt_bytes, decrypt_text

TIMEOUT = 30
USER_AGENT = "ERP-Vity-ADV/1.0"


class BancoErro(Exception):
    pass


@dataclass
class Emissao:
    id_externo: str
    link_pagamento: str = ""
    link_boleto: str = ""
    linha_digitavel: str = ""
    pix_copia_cola: str = ""
    pix_qrcode: str = ""


@dataclass
class Situacao:
    status: str  # um valor de Cobranca.Status
    valor_pago: Decimal | None = None
    valor_liquido: Decimal | None = None
    pago_em: date | None = None
    metodo: str = ""  # um valor de Pagamento.MetodoPagamento
    emissao: dict = field(default_factory=dict)  # campos de Emissao para completar (ex.: linha digitável)


def somente_digitos(valor):
    return "".join(ch for ch in str(valor or "") if ch.isdigit())


def data_iso(texto):
    try:
        return date.fromisoformat(str(texto)[:10])
    except ValueError:
        return None


def link_https(valor):
    texto = str(valor or "")
    return texto[:500] if texto.startswith("https://") else ""


class Provedor:
    codigo = ""
    nome = ""
    formas = set()  # valores de Cobranca.Forma
    max_parcelas = 1
    descricao = ""
    campos = ()  # campos do formulário de configuração
    passos = ()
    exige_endereco = False
    gera_pdf = False  # boleto em PDF baixado pela API (sem link público)

    def __init__(self, config):
        self.config = config

    # --- credenciais -------------------------------------------------------------------
    def _segredo(self, campo):
        valor = getattr(self.config, campo)
        if not valor:
            return ""
        try:
            return decrypt_text(valor)
        except ImproperlyConfigured as exc:
            raise BancoErro(str(exc)) from exc

    def _segredo_bytes(self, campo):
        valor = getattr(self.config, campo)
        if not valor:
            return b""
        try:
            return decrypt_bytes(valor)
        except ImproperlyConfigured as exc:
            raise BancoErro(str(exc)) from exc

    @property
    def producao(self):
        return self.config.ambiente == "producao"

    # --- HTTP --------------------------------------------------------------------------
    def _contexto_ssl(self):
        return None

    def _http(self, metodo, url, *, json_body=None, form=None, headers=None, params=None, bruto=False):
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params)
        cabecalhos = {"Accept": "application/json", "User-Agent": USER_AGENT, **(headers or {})}
        corpo = None
        if json_body is not None:
            corpo = json.dumps(json_body).encode()
            cabecalhos["Content-Type"] = "application/json"
        elif form is not None:
            corpo = urlencode(form).encode()
            cabecalhos["Content-Type"] = "application/x-www-form-urlencoded"
        contexto = self._contexto_ssl()
        try:
            with urlopen(Request(url, data=corpo, headers=cabecalhos, method=metodo), timeout=TIMEOUT, context=contexto) as r:
                conteudo = r.read()
        except HTTPError as exc:
            raise BancoErro(self._erro_http(exc)) from exc
        except (URLError, TimeoutError, OSError, HTTPException) as exc:
            raise BancoErro(f"Não foi possível conectar ao {self.nome} ({type(exc).__name__}). Tente de novo.") from exc
        finally:
            self._limpar_ssl()
        if bruto:
            return conteudo
        try:
            return json.loads(conteudo or b"{}")
        except ValueError as exc:
            raise BancoErro(f"O {self.nome} devolveu uma resposta inesperada.") from exc

    def _limpar_ssl(self):
        pass

    def _erro_http(self, exc):
        detalhe = ""
        try:
            dados = json.loads(exc.read() or b"{}")
            detalhe = self._detalhe_erro(dados)
        except (ValueError, AttributeError, TypeError):
            pass
        if exc.code in (401, 403):
            return f"O {self.nome} recusou as credenciais. Confira as chaves e o ambiente (testes ou produção)."
        return f"O {self.nome} respondeu com erro {exc.code}{': ' + detalhe if detalhe else ''}."

    def _detalhe_erro(self, dados):
        if isinstance(dados, dict):
            for chave in ("message", "detail", "title", "error_description", "error"):
                if dados.get(chave):
                    return str(dados[chave])[:300]
        return ""

    # --- validações comuns -------------------------------------------------------------
    def validar_pagador(self, conta):
        documento = somente_digitos(conta.documento)
        if len(documento) not in (11, 14):
            raise BancoErro(f"O cliente {conta.nome} precisa ter CPF ou CNPJ válido no cadastro.")
        if self.exige_endereco:
            faltando = [rotulo for campo, rotulo in (("endereco", "endereço"), ("cidade", "cidade"), ("uf", "UF"), ("cep", "CEP"))
                        if not getattr(conta, campo, "")]
            if faltando:
                raise BancoErro(f"O {self.nome} exige o endereço do pagador. Complete no cadastro do cliente: {', '.join(faltando)}.")
        return documento

    # --- interface ---------------------------------------------------------------------
    def testar(self):
        raise NotImplementedError

    def emitir(self, cobranca, *, webhook_url=""):
        raise NotImplementedError

    def consultar(self, cobranca):
        raise NotImplementedError

    def cancelar(self, cobranca):
        raise NotImplementedError

    def pdf(self, cobranca):
        raise BancoErro("Este banco fornece o boleto pelo link de pagamento.")

    def webhook(self, request, localizar):
        """Devolve uma lista de (cobranca, Situacao|None). None = consultar o banco de novo."""
        raise NotImplementedError

    def registrar_webhook(self, url):
        raise BancoErro(f"No {self.nome}, cadastre a URL do webhook no painel da conta.")


class ComCertificado:
    """mTLS: grava certificado e chave em arquivos temporários só durante a chamada."""

    _arquivos = ()

    def _contexto_ssl(self):
        certificado = self._segredo_bytes("certificado_encrypted")
        chave = self._segredo_bytes("chave_privada_encrypted")
        if not certificado or not chave:
            raise BancoErro(f"Envie o certificado (.crt) e a chave (.key) da aplicação do {self.nome}.")
        arquivos = []
        for conteudo in (certificado, chave):
            descritor, caminho = tempfile.mkstemp(suffix=".pem")
            with os.fdopen(descritor, "wb") as arquivo:
                arquivo.write(conteudo)
            os.chmod(caminho, 0o600)
            arquivos.append(caminho)
        self._arquivos = arquivos
        contexto = ssl.create_default_context()
        try:
            contexto.load_cert_chain(arquivos[0], arquivos[1])
        except ssl.SSLError as exc:
            self._limpar_ssl()
            raise BancoErro("O certificado ou a chave da aplicação são inválidos (ou não combinam).") from exc
        return contexto

    def _limpar_ssl(self):
        for caminho in self._arquivos:
            try:
                os.remove(caminho)
            except OSError:
                pass
        self._arquivos = ()
