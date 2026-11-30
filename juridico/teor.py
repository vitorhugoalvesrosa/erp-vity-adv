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


# --- Leitura organizada da publicação --------------------------------------------------------------

NUMEROS_POR_EXTENSO = {
    "um": 1, "dois": 2, "três": 3, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8,
    "nove": 9, "dez": 10, "onze": 11, "doze": 12, "treze": 13, "quatorze": 14, "catorze": 14, "quinze": 15,
    "dezesseis": 16, "dezessete": 17, "dezoito": 18, "dezenove": 19, "vinte": 20, "trinta": 30,
    "quarenta": 40, "quarenta e cinco": 45, "sessenta": 60, "noventa": 90,
}
_EXTENSO = "|".join(sorted(NUMEROS_POR_EXTENSO, key=len, reverse=True))
_PRAZO = re.compile(
    rf"\b(?:no\s+)?prazo\s*(?:legal\s*)?(?:de|:)?\s*(?:(\d{{1,3}})|({_EXTENSO}))\s*(?:\(\s*[\wçãéêíóú ]+\s*\)\s*)?dias(?:\s+(?:úteis|uteis|corridos))?",
    re.I,
)
_ADVOGADOS = re.compile(r"\s*[-–]?\s*\bADVS?\.?(?:\(S\))?\s*:\s*(.+)$", re.I | re.S)
_INICIO_DECISAO = re.compile(
    r"^(vistos|intime|int\.|despacho|decis[ãa]o|senten[çc]a|ante |diante |defiro|indefiro|manifeste|cite|"
    r"fls?\.|trata-se|certifico|ciência|ciencia|ato ordinat|nos termos|considerando|tendo em vista|ao |à )",
    re.I,
)


def titulo_legivel(texto):
    """'Intimação · CUMPRIMENTO DE SENTENçA' → 'Intimação · Cumprimento de sentença'."""
    partes = []
    for parte in str(texto or "").split(" · "):
        letras = [c for c in parte if c.isalpha()]
        maiusculas = sum(1 for c in letras if c.isupper())
        if letras and maiusculas / len(letras) > 0.7:
            parte = parte.lower()
            parte = parte[:1].upper() + parte[1:]
        partes.append(parte)
    return " · ".join(partes)


def _numero_de_dias(achado):
    if achado.group(1):
        return int(achado.group(1))
    return NUMEROS_POR_EXTENSO.get(achado.group(2).lower())


def _destacar_prazos(texto):
    from django.utils.html import escape

    pedacos, inicio = [], 0
    for achado in _PRAZO.finditer(texto):
        pedacos.append(escape(texto[inicio:achado.start()]))
        pedacos.append(f'<mark class="pub-prazo">{escape(achado.group(0))}</mark>')
        inicio = achado.end()
    pedacos.append(escape(texto[inicio:]))
    return "".join(pedacos)


def _separar_advogados(lista):
    """'FULANO (OAB 1/SP), BELTRANA (OAB 2/RJ)' → ['FULANO (OAB 1/SP)', 'BELTRANA (OAB 2/RJ)']."""
    itens = re.split(r"(?<=\))\s*[,;]\s*", lista.strip().rstrip("."))
    vistos, saida = set(), []
    for item in itens:
        item = item.strip(" ,;.")
        if item and item.upper() not in vistos:
            vistos.add(item.upper())
            saida.append(item)
    return saida


def estruturar_teor(texto, oab_destaque=""):
    """Divide o teor em cabeçalho (processo, classe, partes), parágrafos e advogados intimados.

    Devolve {"cabecalho": [...], "paragrafos": [html seguro], "advogados": [{"nome", "destaque"}],
    "prazo_dias": int | None, "prazo_texto": str}.
    """
    from django.utils.safestring import mark_safe

    texto = str(texto or "").strip()
    advogados = []
    achado = _ADVOGADOS.search(texto)
    if achado:
        advogados = _separar_advogados(achado.group(1))
        texto = texto[: achado.start()].rstrip(" -–")

    paragrafos = [p.strip() for p in re.split(r"\n\s*\n", texto) if p.strip()]
    cabecalho = []
    if paragrafos:
        # Formato comum do DJEN (TJSP e outros): "Processo X - Classe - Assunto - Parte - Parte - Vistos. ..."
        segmentos = [s.strip() for s in re.split(r"\s+[-–]\s+", paragrafos[0])]
        corte = next(
            (i for i, s in enumerate(segmentos) if i >= 1 and (_INICIO_DECISAO.match(s) or len(s) > 160)), None
        )
        if corte and corte >= 2 and len(segmentos) >= 3:
            cabecalho = [s for s in segmentos[:corte] if s.strip(" -–")]
            resto = " - ".join(segmentos[corte:]).strip()
            paragrafos = ([resto] if resto else []) + paragrafos[1:]

    prazo = next((m for p in paragrafos for m in _PRAZO.finditer(p)), None)
    digitos_oab = re.sub(r"\D", "", oab_destaque or "")
    return {
        "cabecalho": cabecalho,
        "paragrafos": [mark_safe(_destacar_prazos(p).replace("\n", "<br>")) for p in paragrafos],
        "advogados": [
            {"nome": nome, "destaque": bool(digitos_oab) and digitos_oab in re.sub(r"\D", "", nome)}
            for nome in advogados
        ],
        "prazo_dias": _numero_de_dias(prazo) if prazo else None,
        "prazo_texto": prazo.group(0) if prazo else "",
    }
