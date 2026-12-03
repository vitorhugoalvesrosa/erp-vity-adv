"""Regras da gestão de documentos dos clientes."""

import re
import unicodedata

from .models import AnexoCliente

Categoria = AnexoCliente.Categoria

# Palavras no nome do arquivo ou na descrição → tipo de documento (a primeira que bater vence).
PALAVRAS = (
    (Categoria.PROCURACAO, ("procuracao", "substabelecimento")),
    (Categoria.CONTRATO_HONORARIOS, ("contrato de honorarios", "honorarios")),
    (Categoria.ATOS_SOCIETARIOS, ("contrato social", "estatuto", "ata ", "alteracao contratual", "junta comercial")),
    (Categoria.RESIDENCIA, ("comprovante de residencia", "comprovante de endereco", "residencia", "conta de luz", "conta de agua")),
    (Categoria.RENDA, ("holerite", "contracheque", "imposto de renda", "irpf", "extrato", "comprovante de renda")),
    (Categoria.DECLARACAO, ("declaracao", "hipossuficiencia")),
    (Categoria.IDENTIDADE, ("rg", "identidade", "cnh", "habilitacao", "passaporte")),
    (Categoria.CPF_CNPJ, ("cpf", "cnpj")),
    (Categoria.PROCESSUAL, ("peticao", "sentenca", "decisao", "acordao", "despacho", "intimacao")),
)


def _norm(texto):
    texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return " " + re.sub(r"[^a-z0-9]+", " ", texto).strip() + " "


def sugerir_categoria(*textos):
    texto = _norm(" ".join(t for t in textos if t))
    for categoria, palavras in PALAVRAS:
        if any(f" {palavra.strip()} " in texto for palavra in palavras):
            return categoria
    return Categoria.OUTRO


def checklist(conta, anexos):
    """Documentos essenciais do tipo de pessoa e se já há anexo de cada um."""
    tipo = conta.tipo_pessoa if conta.tipo_pessoa in AnexoCliente.ESSENCIAIS else "pf"
    presentes = {}
    for anexo in anexos:
        atual = presentes.get(anexo.categoria)
        # Vale o documento mais favorável: sem vencimento ou com o vencimento mais distante.
        if atual is None or (atual.validade and (not anexo.validade or anexo.validade > atual.validade)):
            presentes[anexo.categoria] = anexo
    itens = []
    for categoria in AnexoCliente.ESSENCIAIS[tipo]:
        anexo = presentes.get(categoria)
        situacao = "pendente" if not anexo else (anexo.situacao_validade if anexo.situacao_validade in ("vencido", "a_vencer") else "ok")
        itens.append({"categoria": categoria, "rotulo": Categoria(categoria).label, "anexo": anexo, "situacao": situacao})
    return itens
