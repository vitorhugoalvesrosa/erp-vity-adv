"""Relatórios das telas do ERP em Excel (.xlsx) e PDF.

Cada tela monta um Relatorio (título, colunas, linhas e os filtros aplicados) com
os mesmos dados que mostra e chama resposta_relatorio(); o formato e o visual
ficam padronizados aqui.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from django.http import Http404, HttpResponse
from django.utils import timezone
from django.utils.text import slugify
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .models import CompanyProfile

FORMATOS = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}
MAX_LINHAS = {"xlsx": 20000, "pdf": 3000}
# Tipos de coluna: text, number, currency, date, datetime.
NUMERICOS = {"number", "currency"}


@dataclass
class Relatorio:
    titulo: str
    colunas: list  # [(rótulo, tipo)]
    linhas: list = field(default_factory=list)  # [[valor, ...]]
    filtros: list = field(default_factory=list)  # ["Busca: fulano", ...]
    usuario: object = None
    total_registros: int = None  # quando as linhas foram cortadas pelo limite

    @property
    def nome_arquivo(self):
        return f"{slugify(self.titulo)[:60] or 'relatorio'}-{timezone.localdate():%Y-%m-%d}"


def _texto(valor):
    if valor is None:
        return ""
    if isinstance(valor, bool):
        return "Sim" if valor else "Não"
    if isinstance(valor, datetime):
        return timezone.localtime(valor).strftime("%d/%m/%Y %H:%M") if timezone.is_aware(valor) else valor.strftime("%d/%m/%Y %H:%M")
    if isinstance(valor, date):
        return valor.strftime("%d/%m/%Y")
    return str(valor)


def formatar_moeda(valor):
    return f"R$ {Decimal(valor or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def formatar_numero(valor):
    numero = Decimal(valor or 0)
    if numero == numero.to_integral_value():
        return f"{int(numero):,}".replace(",", ".")
    return f"{numero:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _numero(valor):
    if valor in (None, ""):
        return None
    try:
        return Decimal(str(valor))
    except Exception:
        return None


def _totais(relatorio):
    totais = []
    tem = False
    for indice, (_rotulo, tipo) in enumerate(relatorio.colunas):
        if tipo == "currency":
            soma = sum((_numero(linha[indice]) or Decimal(0) for linha in relatorio.linhas), Decimal(0))
            totais.append(soma)
            tem = True
        else:
            totais.append(None)
    return totais if tem else None


def _usuario(relatorio):
    usuario = relatorio.usuario
    if not usuario:
        return ""
    return usuario.get_full_name() or usuario.get_username()


def _empresa():
    return CompanyProfile.objects.first()


# ---------------------------------------------------------------- Excel

def gerar_xlsx(relatorio):
    livro = Workbook()
    aba = livro.active
    aba.title = relatorio.titulo[:31].replace("/", "-") or "Relatório"
    empresa = _empresa()
    n = len(relatorio.colunas)
    ultima = get_column_letter(max(n, 1))

    aba["A1"] = relatorio.titulo
    aba["A1"].font = Font(bold=True, size=14)
    aba.merge_cells(f"A1:{ultima}1")
    info = f"Gerado em {timezone.localtime():%d/%m/%Y %H:%M}"
    if _usuario(relatorio):
        info += f" por {_usuario(relatorio)}"
    if empresa:
        info = f"{empresa.trade_name or empresa.legal_name} · {info}"
    aba["A2"] = info
    aba["A2"].font = Font(color="666666", size=9)
    aba.merge_cells(f"A2:{ultima}2")
    linha_atual = 3
    if relatorio.filtros:
        aba.cell(row=3, column=1, value="Filtros: " + " · ".join(relatorio.filtros)).font = Font(color="666666", size=9)
        aba.merge_cells(f"A3:{ultima}3")
        linha_atual = 4
    linha_cabecalho = linha_atual + 1

    cor = (empresa.primary_color if empresa and empresa.primary_color else "#0B7A83").lstrip("#")
    borda = Side(style="thin", color="D0D5DD")
    for coluna, (rotulo, tipo) in enumerate(relatorio.colunas, start=1):
        celula = aba.cell(row=linha_cabecalho, column=coluna, value=rotulo)
        celula.font = Font(bold=True, color="FFFFFF")
        celula.fill = PatternFill("solid", fgColor=cor)
        celula.alignment = Alignment(horizontal="right" if tipo in NUMERICOS else "left", vertical="center", wrap_text=True)

    larguras = [len(rotulo) + 2 for rotulo, _ in relatorio.colunas]
    for deslocamento, linha in enumerate(relatorio.linhas, start=1):
        for coluna, (valor, (_rotulo, tipo)) in enumerate(zip(linha, relatorio.colunas), start=1):
            if tipo in NUMERICOS:
                numero = _numero(valor)
                conteudo = float(numero) if numero is not None else None
            elif tipo == "date" and isinstance(valor, (date, datetime)):
                conteudo = valor.date() if isinstance(valor, datetime) else valor
            elif tipo == "datetime" and isinstance(valor, datetime):
                conteudo = timezone.localtime(valor).replace(tzinfo=None) if timezone.is_aware(valor) else valor
            else:
                conteudo = _texto(valor)
            celula = aba.cell(row=linha_cabecalho + deslocamento, column=coluna, value=conteudo)
            celula.border = Border(bottom=borda)
            if tipo == "currency":
                celula.number_format = '"R$" #,##0.00'
            elif tipo == "number":
                celula.number_format = "#,##0.##"
            elif tipo == "date":
                celula.number_format = "DD/MM/YYYY"
            elif tipo == "datetime":
                celula.number_format = "DD/MM/YYYY HH:MM"
            larguras[coluna - 1] = max(larguras[coluna - 1], min(len(_texto(valor)) + 2, 60))

    totais = _totais(relatorio)
    linha_total = linha_cabecalho + len(relatorio.linhas) + 1
    if totais and relatorio.linhas:
        aba.cell(row=linha_total, column=1, value="Total").font = Font(bold=True)
        for coluna, total in enumerate(totais, start=1):
            if total is not None:
                celula = aba.cell(row=linha_total, column=coluna, value=float(total))
                celula.font = Font(bold=True)
                celula.number_format = '"R$" #,##0.00'
                celula.border = Border(top=Side(style="thin", color="333333"))
    if relatorio.total_registros and relatorio.total_registros > len(relatorio.linhas):
        aba.cell(
            row=linha_total + 1,
            column=1,
            value=f"Mostrando {len(relatorio.linhas)} de {relatorio.total_registros} registros. Refine os filtros para ver o restante.",
        ).font = Font(italic=True, color="B45309")

    for coluna, largura in enumerate(larguras, start=1):
        aba.column_dimensions[get_column_letter(coluna)].width = max(10, largura)
    aba.freeze_panes = aba.cell(row=linha_cabecalho + 1, column=1)
    if relatorio.linhas:
        aba.auto_filter.ref = f"A{linha_cabecalho}:{ultima}{linha_cabecalho + len(relatorio.linhas)}"
    aba.page_setup.orientation = "landscape" if n > 5 else "portrait"
    aba.page_setup.fitToWidth = 1
    aba.sheet_properties.pageSetUpPr.fitToPage = True
    aba.print_title_rows = f"{linha_cabecalho}:{linha_cabecalho}"

    saida = BytesIO()
    livro.save(saida)
    return saida.getvalue()


# ---------------------------------------------------------------- PDF

def _formatar_pdf(valor, tipo):
    if tipo == "currency":
        return formatar_moeda(_numero(valor)) if _numero(valor) is not None else ""
    if tipo == "number":
        return formatar_numero(_numero(valor)) if _numero(valor) is not None else ""
    texto = _texto(valor)
    return texto if len(texto) <= 400 else texto[:400] + "…"


class _Estilos:
    def __init__(self, primaria):
        self.primaria = primaria
        self.titulo = ParagraphStyle("Titulo", fontName="Helvetica-Bold", fontSize=14, leading=18, textColor=primaria)
        self.secao = ParagraphStyle(
            "Secao", fontName="Helvetica-Bold", fontSize=10.5, leading=14, textColor=primaria, spaceBefore=6, spaceAfter=3
        )
        self.info = ParagraphStyle("Info", fontName="Helvetica", fontSize=8, leading=11, textColor=colors.HexColor("#555555"))
        self.celula = ParagraphStyle("Celula", fontName="Helvetica", fontSize=7.5, leading=9.5)
        self.celula_num = ParagraphStyle("CelulaNum", parent=self.celula, alignment=2)
        self.rotulo = ParagraphStyle("Rotulo", parent=self.celula, fontName="Helvetica-Bold", textColor=colors.HexColor("#475467"))
        self.cabecalho = ParagraphStyle("Cabecalho", parent=self.celula, fontName="Helvetica-Bold", textColor=colors.white)
        self.cabecalho_num = ParagraphStyle("CabecalhoNum", parent=self.cabecalho, alignment=2)


def _tabela(relatorio, largura_util, estilos, vazio="Nenhum registro encontrado com estes filtros."):
    numerico = [tipo in NUMERICOS for _rotulo, tipo in relatorio.colunas]
    dados = [
        [Paragraph(escape(rotulo), estilos.cabecalho_num if numerico[i] else estilos.cabecalho) for i, (rotulo, _t) in enumerate(relatorio.colunas)]
    ]
    for linha in relatorio.linhas:
        dados.append(
            [
                Paragraph(escape(_formatar_pdf(valor, tipo)).replace("\n", "<br/>"), estilos.celula_num if numerico[i] else estilos.celula)
                for i, (valor, (_r, tipo)) in enumerate(zip(linha, relatorio.colunas))
            ]
        )
    totais = _totais(relatorio)
    if totais and relatorio.linhas:
        dados.append(
            [
                Paragraph(
                    "<b>Total</b>" if i == 0 else (f"<b>{formatar_moeda(t)}</b>" if t is not None else ""),
                    estilos.celula_num if numerico[i] else estilos.celula,
                )
                for i, t in enumerate(totais)
            ]
        )
    if not relatorio.linhas:
        dados.append([Paragraph(escape(vazio), estilos.celula)] + [""] * (len(relatorio.colunas) - 1))

    pesos = []
    for i, (rotulo, tipo) in enumerate(relatorio.colunas):
        maior = max([len(rotulo)] + [len(_formatar_pdf(linha[i], tipo)) for linha in relatorio.linhas[:200]])
        pesos.append(min(max(maior, 6), 45))
    soma = sum(pesos) or 1
    tabela = Table(dados, colWidths=[largura_util * peso / soma for peso in pesos], repeatRows=1)
    estilo = [
        ("BACKGROUND", (0, 0), (-1, 0), estilos.primaria),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#DCE2E8")),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]
    for indice in range(1, len(relatorio.linhas) + 1, 2):
        estilo.append(("BACKGROUND", (0, indice), (-1, indice), colors.HexColor("#F6F8FA")))
    if totais and relatorio.linhas:
        estilo.append(("LINEABOVE", (0, -1), (-1, -1), 0.8, colors.HexColor("#333333")))
    if not relatorio.linhas:
        estilo.append(("SPAN", (0, 1), (-1, 1)))
    tabela.setStyle(TableStyle(estilo))
    return tabela


def gerar_pdf_secoes(titulo, secoes, usuario=None, subtitulo="", dados=None, paisagem=False, filtros=None):
    """PDF com cabeçalho (logo, título), bloco opcional de dados [(rótulo, valor)] e várias tabelas.

    secoes: [(título da seção ou "", Relatorio)]
    """
    empresa = _empresa()
    tamanho = landscape(A4) if paisagem else A4
    margem = 14 * mm
    largura_util = tamanho[0] - 2 * margem
    buffer = BytesIO()
    nome_empresa = (empresa.trade_name or empresa.legal_name) if empresa else "ERP Vity ADV"
    documento = SimpleDocTemplate(
        buffer, pagesize=tamanho, leftMargin=margem, rightMargin=margem, topMargin=14 * mm, bottomMargin=16 * mm,
        title=titulo, author=nome_empresa,
    )
    estilos = _Estilos(colors.HexColor(empresa.primary_color if empresa and empresa.primary_color else "#0B7A83"))

    historia = []
    topo = [Paragraph(escape(titulo), estilos.titulo)]
    detalhes = f"{escape(nome_empresa)} · gerado em {timezone.localtime():%d/%m/%Y %H:%M}"
    if usuario:
        detalhes += f" por {escape(usuario.get_full_name() or usuario.get_username())}"
    if subtitulo:
        detalhes += f" · {escape(subtitulo)}"
    topo.append(Paragraph(detalhes, estilos.info))
    if filtros:
        topo.append(Paragraph("Filtros: " + escape(" · ".join(filtros)), estilos.info))
    if empresa and empresa.has_logo:
        try:
            logo = Image(BytesIO(bytes(empresa.logo_data)), width=30 * mm, height=14 * mm, kind="proportional")
            cabeca = Table([[topo, logo]], colWidths=[largura_util - 34 * mm, 34 * mm])
            cabeca.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (1, 0), (1, 0), "RIGHT"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
            historia.append(cabeca)
        except Exception:
            historia.extend(topo)
    else:
        historia.extend(topo)
    historia.append(Spacer(1, 5 * mm))

    if dados:
        linhas = [
            [Paragraph(escape(rotulo), estilos.rotulo), Paragraph(escape(_texto(valor) or "—").replace("\n", "<br/>"), estilos.celula)]
            for rotulo, valor in dados
        ]
        bloco = Table(linhas, colWidths=[42 * mm, largura_util - 42 * mm])
        bloco.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F1F4F7")),
            ("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#DCE2E8")),
            ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#DCE2E8")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        historia.extend([bloco, Spacer(1, 4 * mm)])

    for titulo_secao, relatorio in secoes:
        if titulo_secao:
            total = relatorio.total_registros if relatorio.total_registros is not None else len(relatorio.linhas)
            historia.append(Paragraph(f"{escape(titulo_secao)} <font size=8 color='#667085'>({total})</font>", estilos.secao))
        historia.append(_tabela(relatorio, largura_util, estilos, vazio="Nenhum registro." if titulo_secao else "Nenhum registro encontrado com estes filtros."))
        if relatorio.total_registros and relatorio.total_registros > len(relatorio.linhas):
            historia.append(Spacer(1, 2 * mm))
            historia.append(
                Paragraph(
                    f"Mostrando {len(relatorio.linhas)} de {relatorio.total_registros} registros."
                    + ("" if titulo_secao else " Refine os filtros ou use o Excel para ver todos."),
                    estilos.info,
                )
            )
        historia.append(Spacer(1, 3 * mm))

    def rodape(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#667085"))
        canvas.drawString(margem, 9 * mm, titulo[:90])
        canvas.drawRightString(tamanho[0] - margem, 9 * mm, f"Página {doc.page}")
        canvas.restoreState()

    documento.build(historia, onFirstPage=rodape, onLaterPages=rodape)
    return buffer.getvalue()


def gerar_pdf(relatorio):
    total = relatorio.total_registros or len(relatorio.linhas)
    return gerar_pdf_secoes(
        relatorio.titulo,
        [("", relatorio)],
        usuario=relatorio.usuario,
        subtitulo=f"{total} registro{'s' if total != 1 else ''}",
        paisagem=len(relatorio.colunas) > 5,
        filtros=relatorio.filtros,
    )


def resposta_relatorio(relatorio, formato):
    if formato not in FORMATOS:
        raise Http404("Formato de relatório não suportado.")
    conteudo = gerar_xlsx(relatorio) if formato == "xlsx" else gerar_pdf(relatorio)
    response = HttpResponse(conteudo, content_type=FORMATOS[formato])
    disposicao = "inline" if formato == "pdf" else "attachment"
    response["Content-Disposition"] = f'{disposicao}; filename="{relatorio.nome_arquivo}.{formato}"'
    return response


def limite_de_linhas(formato):
    return MAX_LINHAS.get(formato, MAX_LINHAS["pdf"])


# ---------------------------------------------------------------- Compatibilidade com as telas trazidas do DEV
# Agenda da equipe e Feriados exportam pela própria página (?exportar=xlsx|pdf).


def formato_pedido(request):
    formato = request.GET.get("exportar", "")
    return formato if formato in FORMATOS else None


def filtros_usados(*pares):
    """Só os filtros preenchidos, no formato "Rótulo: valor" usado no cabeçalho do relatório."""
    return [f"{rotulo}: {valor}" for rotulo, valor in pares if valor not in (None, "", [], ())]


def exportar(request, titulo, colunas, linhas, filtros=(), total=None):
    formato = formato_pedido(request)
    linhas = list(linhas)
    limite = limite_de_linhas(formato)
    if len(linhas) > limite:
        total = total or len(linhas)
        linhas = linhas[:limite]
    relatorio = Relatorio(
        titulo=titulo,
        colunas=list(colunas),
        linhas=linhas,
        filtros=list(filtros),
        usuario=request.user,
        total_registros=total,
    )
    return resposta_relatorio(relatorio, formato)
