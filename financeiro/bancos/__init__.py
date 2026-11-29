"""Bancos e plataformas de cobrança disponíveis."""

from .asaas import Asaas
from .base import BancoErro, Emissao, Provedor, Situacao
from .efi import Efi
from .inter import Inter
from .mercadopago import MercadoPago

PROVEDORES = {p.codigo: p for p in (Asaas, Inter, MercadoPago, Efi)}


def provedor(config):
    try:
        return PROVEDORES[config.provedor](config)
    except KeyError as exc:
        raise BancoErro(f"Banco não suportado: {config.provedor}.") from exc


__all__ = ["BancoErro", "Emissao", "PROVEDORES", "Provedor", "Situacao", "provedor"]
