"""Converte o teor das publicações do DJEN (HTML com entidades) em texto legível."""

import html
import re

_DESCARTAR = re.compile(r"<\s*(script|style|head)\b[^>]*>.*?<\s*/\s*\1\s*>", re.I | re.S)
_PARAGRAFO = re.compile(r"<\s*/?\s*(p|div|section|article|header|footer|table|ul|ol|h[1-6]|blockquote)\b[^>]*>", re.I)
_LINHA = re.compile(r"<\s*(br|hr)\b[^>]*>|<\s*/\s*(tr|dt|dd)\s*>", re.I)
_ITEM = re.compile(r"<\s*li\b[^>]*>", re.I)
_CELULA = re.compile(r"<\s*/\s*(td|th)\s*>", re.I)
_TAG = re.compile(r"<[^>]+>")
_ESPACOS = re.compile(r"[ \t    ​]+")


def limpar_teor(bruto):
    """HTML do DJEN → texto com parágrafos separados por linha em branco e itens com "•"."""
    texto = str(bruto or "")
    if not texto.strip():
        return ""
    # Algumas publicações chegam com o HTML escapado ("&lt;p&gt;"): desfaz antes de tratar as tags.
    if "&lt;" in texto and texto.count("<") < texto.count("&lt;"):
        texto = html.unescape(texto)
    texto = _DESCARTAR.sub(" ", texto)
    texto = _ITEM.sub("\n• ", texto)
    texto = _CELULA.sub(" ", texto)
    texto = _LINHA.sub("\n", texto)
    texto = _PARAGRAFO.sub("\n\n", texto)
    texto = html.unescape(_TAG.sub("", texto))
    linhas = []
    for linha in texto.splitlines():
        linha = _ESPACOS.sub(" ", linha).strip()
        linha = re.sub(r"\s+([:;,.])(?=\s|$)", r"\1", linha)  # "AUTOR : FULANO" → "AUTOR: FULANO"
        if linha == "•":
            continue
        if linha or (linhas and linhas[-1]):
            linhas.append(linha)
    return "\n".join(linhas).strip()
