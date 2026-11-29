"""Conciliação por extrato OFX: dá baixa nas parcelas a partir dos créditos de qualquer banco.

O OFX (Money/Quicken) é exportado pelo internet banking de praticamente todos os bancos. O ERP lê
os créditos, sugere a parcela em aberto de mesmo valor (e vencimento próximo) e o usuário confirma.
"""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction

from .models import ContaReceber, Pagamento, TransacaoConciliada

MAX_OFX = 5 * 1024 * 1024
JANELA_DIAS = 20


class OFXErro(Exception):
    pass


@dataclass
class Credito:
    fitid: str
    data: date
    valor: Decimal
    descricao: str
    sugestoes: list = field(default_factory=list)
    ja_conciliada: bool = False


def _tag(bloco, nome):
    achado = re.search(rf"<{nome}>([^<\r\n]*)", bloco, re.IGNORECASE)
    return achado.group(1).strip() if achado else ""


def _data(texto):
    digitos = re.sub(r"\D", "", texto)[:8]
    try:
        return date(int(digitos[:4]), int(digitos[4:6]), int(digitos[6:8]))
    except (ValueError, IndexError):
        return None


def ler_ofx(conteudo: bytes):
    """Devolve (identificação da conta, [Credito]). Aceita OFX 1.x (SGML) e 2.x (XML)."""
    if len(conteudo) > MAX_OFX:
        raise OFXErro("Arquivo grande demais (máximo 5 MB).")
    texto = None
    for codificacao in ("utf-8", "cp1252", "latin-1"):
        try:
            texto = conteudo.decode(codificacao)
            break
        except UnicodeDecodeError:
            continue
    if not texto or "<STMTTRN>" not in texto.upper():
        raise OFXErro("O arquivo não parece um extrato OFX. No internet banking, exporte o extrato em formato OFX (Money).")
    banco = "-".join(p for p in (_tag(texto, "BANKID"), _tag(texto, "BRANCHID"), _tag(texto, "ACCTID")) if p)[:60]
    creditos = []
    for bloco in re.findall(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|</BANKTRANLIST>)", texto, re.IGNORECASE | re.DOTALL):
        try:
            valor = Decimal(_tag(bloco, "TRNAMT").replace(",", "."))
        except InvalidOperation:
            continue
        data_lancamento = _data(_tag(bloco, "DTPOSTED"))
        if valor <= 0 or not data_lancamento:
            continue
        fitid = _tag(bloco, "FITID") or f"{data_lancamento:%Y%m%d}-{valor}-{len(creditos)}"
        descricao = " ".join(p for p in (_tag(bloco, "NAME"), _tag(bloco, "MEMO")) if p)[:255]
        creditos.append(Credito(fitid=fitid[:120], data=data_lancamento, valor=valor.quantize(Decimal("0.01")), descricao=descricao))
    return banco, creditos


def _normalizar(texto):
    import unicodedata

    texto = unicodedata.normalize("NFKD", (texto or "").upper())
    return "".join(ch for ch in texto if not unicodedata.combining(ch))


def sugerir(banco, creditos):
    """Para cada crédito, as parcelas em aberto com o mesmo valor, da mais provável para a menos provável."""
    conciliadas = set(TransacaoConciliada.objects.filter(banco=banco, fitid__in=[c.fitid for c in creditos]).values_list("fitid", flat=True))
    abertas = list(
        ContaReceber.objects.exclude(status_pagamento=ContaReceber.StatusPagamento.PAGO)
        .filter(valor_parcela__in={c.valor for c in creditos}).select_related("conta")
    )
    for credito in creditos:
        credito.ja_conciliada = credito.fitid in conciliadas
        if credito.ja_conciliada:
            continue
        memo = _normalizar(credito.descricao)
        candidatas = []
        for parcela in abertas:
            if parcela.valor_parcela != credito.valor:
                continue
            distancia = abs((parcela.data_vencimento - credito.data).days)
            nome = [p for p in _normalizar(parcela.conta.nome).split() if len(p) > 2]
            bate_nome = any(p in memo for p in nome)
            if distancia > JANELA_DIAS * 3 and not bate_nome:
                continue
            candidatas.append((0 if bate_nome else 1, distancia, parcela))
        candidatas.sort(key=lambda c: (c[0], c[1]))
        credito.sugestoes = [c[2] for c in candidatas[:5]]
    return creditos


@transaction.atomic
def conciliar(banco, credito: Credito, parcela_id, usuario=None):
    """Dá baixa na parcela com o crédito do extrato. Idempotente pelo FITID."""
    if TransacaoConciliada.objects.filter(banco=banco, fitid=credito.fitid).exists():
        return None
    parcela = ContaReceber.objects.select_for_update().get(pk=parcela_id)
    if parcela.status_pagamento == ContaReceber.StatusPagamento.PAGO:
        return None
    metodo = Pagamento.MetodoPagamento.PIX if "PIX" in credito.descricao.upper() else Pagamento.MetodoPagamento.TRANSFERENCIA
    if "BOLETO" in credito.descricao.upper() or "TITULO" in _normalizar(credito.descricao):
        metodo = Pagamento.MetodoPagamento.BOLETO
    pagamento = Pagamento.objects.create(conta_receber=parcela, valor=credito.valor, data_pagamento=credito.data, metodo_pagamento=metodo)
    parcela.status_pagamento = ContaReceber.StatusPagamento.PAGO
    parcela.save()  # dispara as comissões
    return TransacaoConciliada.objects.create(
        banco=banco, fitid=credito.fitid, data=credito.data, valor=credito.valor, descricao=credito.descricao,
        conta_receber=parcela, pagamento=pagamento, conciliado_por=usuario,
    )


def ignorar(banco, credito: Credito, usuario=None):
    TransacaoConciliada.objects.get_or_create(
        banco=banco, fitid=credito.fitid,
        defaults={"data": credito.data, "valor": credito.valor, "descricao": credito.descricao, "ignorada": True, "conciliado_por": usuario},
    )
