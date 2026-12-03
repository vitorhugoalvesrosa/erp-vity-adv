"""Consulta de CEP na base nacional para preencher endereços.

Usa o ViaCEP e, se ele falhar ou não achar o CEP, a BrasilAPI (que reúne a
base dos Correios e outros provedores). A consulta passa pelo servidor: o navegador não precisa
acessar serviços externos e as respostas ficam em cache.
"""

import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.core.cache import cache

TIMEOUT = 6
CACHE_SEGUNDOS = 60 * 60 * 24 * 30  # CEP muda pouco: 30 dias
CACHE_NAO_ENCONTRADO = 60 * 60 * 6
PROVEDORES = (
    ("ViaCEP", "https://viacep.com.br/ws/{cep}/json/"),
    ("BrasilAPI", "https://brasilapi.com.br/api/cep/v2/{cep}"),
)


class CepInvalido(ValueError):
    pass


class CepIndisponivel(RuntimeError):
    """Nenhum provedor respondeu (fora do ar, sem internet, tempo esgotado)."""


def somente_digitos(valor):
    return re.sub(r"\D", "", str(valor or ""))


def formatar_cep(valor):
    d = somente_digitos(valor)
    return f"{d[:5]}-{d[5:]}" if len(d) == 8 else str(valor or "").strip()


def atributos_campo_cep(campos, foco=None):
    """Atributos do campo de CEP para o core/cep.js preencher o endereço.

    campos: {"logradouro": "id_endereco", "bairro": ..., "cidade": ..., "uf": ...}
    """
    from django.urls import reverse

    attrs = {
        "inputmode": "numeric",
        "autocomplete": "postal-code",
        "maxlength": 9,
        "placeholder": "00000-000",
        "data-cep-url": reverse("cep-consulta", args=["00000000"]),
        "data-cep-campos": json.dumps(campos),
    }
    if foco:
        attrs["data-cep-foco"] = foco
    return attrs


def _normalizar(provedor, dados):
    if provedor == "ViaCEP":
        if dados.get("erro"):
            return None
        return {
            "logradouro": dados.get("logradouro") or "",
            "complemento": dados.get("complemento") or "",
            "bairro": dados.get("bairro") or "",
            "cidade": dados.get("localidade") or "",
            "uf": (dados.get("uf") or "").upper(),
        }
    return {
        "logradouro": dados.get("street") or "",
        "complemento": "",
        "bairro": dados.get("neighborhood") or "",
        "cidade": dados.get("city") or "",
        "uf": (dados.get("state") or "").upper(),
    }


def _buscar(provedor, url):
    """Devolve o endereço, None se o CEP não existe, ou levanta CepIndisponivel."""
    requisicao = Request(url, headers={"Accept": "application/json", "User-Agent": "ERP-Vity-ADV/1.0"})
    try:
        with urlopen(requisicao, timeout=TIMEOUT) as resposta:
            dados = json.loads(resposta.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code in (400, 404):
            return None
        raise CepIndisponivel(f"{provedor}: HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise CepIndisponivel(f"{provedor}: {exc}") from exc
    return _normalizar(provedor, dados)


def consultar_cep(cep):
    """Endereço do CEP: dict com cep, logradouro, complemento, bairro, cidade, uf e fonte.

    Devolve None quando o CEP não existe. Levanta CepInvalido se não tiver 8
    dígitos e CepIndisponivel se nenhum provedor responder.
    """
    digitos = somente_digitos(cep)
    if len(digitos) != 8:
        raise CepInvalido("O CEP precisa ter 8 dígitos.")
    chave = f"cep:{digitos}"
    guardado = cache.get(chave)
    if guardado is not None:
        return guardado or None

    falhas = []
    nao_encontrado = False
    for provedor, modelo_url in PROVEDORES:
        try:
            endereco = _buscar(provedor, modelo_url.format(cep=digitos))
        except CepIndisponivel as exc:
            falhas.append(str(exc))
            continue
        if endereco is None:
            # Um provedor pode estar desatualizado: confirma no próximo antes de desistir.
            nao_encontrado = True
            continue
        endereco.update({"cep": formatar_cep(digitos), "fonte": provedor})
        cache.set(chave, endereco, CACHE_SEGUNDOS)
        return endereco

    if nao_encontrado:
        cache.set(chave, {}, CACHE_NAO_ENCONTRADO)
        return None
    raise CepIndisponivel("; ".join(falhas) or "Serviço de CEP indisponível.")
