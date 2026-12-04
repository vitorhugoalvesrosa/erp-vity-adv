"""Feriados para a contagem de prazos em dias úteis.

Fontes:
- Nacionais por lei: Lei 662/1949 (com a redação da Lei 10.607/2002), Lei 6.802/1980 (12/10)
  e Lei 14.759/2023 (20/11). Conferidos com a BrasilAPI (brasilapi.com.br/api/feriados/v1/<ano>).
- Forenses: CPC art. 216 (dias sem expediente forense: Carnaval, Sexta-feira Santa e Corpus Christi),
  CPC art. 220 (prazos suspensos de 20/12 a 20/01) e, na Justiça Federal e tribunais superiores,
  Lei 5.010/1966 art. 62 (Semana Santa de quarta a domingo, 11/08, 01/11 e 08/12).
- Estaduais: lei estadual ou Constituição estadual de cada UF, conforme a tabela "Feriados e pontos
  facultativos estaduais" de pt.wikipedia.org/wiki/Feriados_no_Brasil. Pontos facultativos e datas sem
  base legal indicada ficaram de fora: o escritório cadastra o que o tribunal local declarar.
- Municipais: cadastrados pelo escritório na tela Feriados (lei municipal de cada comarca).
"""

import datetime
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache

LEI_NACIONAL = "Lei 662/1949 (red. Lei 10.607/2002)"


@dataclass(frozen=True)
class Feriado:
    data: datetime.date
    nome: str
    abrangencia: str  # nacional, forense, estadual, municipal, suspensao
    fundamento: str = ""


@dataclass
class Local:
    """Onde corre o processo: define os feriados estaduais, municipais e da Justiça Federal."""

    uf: str = ""
    municipio: str = ""
    federal: bool = False
    estadual: bool = False  # Justiça estadual (TJ): segue a lei de organização judiciária do estado
    tribunal: str = ""  # sigla (TJRJ, TRT1, TRF2...) para os atos de um tribunal só
    orgao: str = ""  # vara/fórum, para atos que atingem um fórum regional ou uma vara
    descricao: list = field(default_factory=list)

    def __str__(self):
        partes = [p for p in (self.municipio, self.uf) if p]
        return "/".join(partes) if partes else "sem local definido"


def pascoa(ano):
    """Domingo de Páscoa (algoritmo de Meeus/Jones/Butcher, calendário gregoriano)."""
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = (h + l - 7 * m + 114) % 31 + 1
    return datetime.date(ano, mes, dia)


def _d(ano, mes, dia):
    return datetime.date(ano, mes, dia)


def nacionais(ano):
    lista = [
        Feriado(_d(ano, 1, 1), "Confraternização Universal", "nacional", LEI_NACIONAL),
        Feriado(_d(ano, 4, 21), "Tiradentes", "nacional", LEI_NACIONAL),
        Feriado(_d(ano, 5, 1), "Dia do Trabalho", "nacional", LEI_NACIONAL),
        Feriado(_d(ano, 9, 7), "Independência do Brasil", "nacional", LEI_NACIONAL),
        Feriado(_d(ano, 10, 12), "Nossa Senhora Aparecida", "nacional", "Lei 6.802/1980"),
        Feriado(_d(ano, 11, 2), "Finados", "nacional", LEI_NACIONAL),
        Feriado(_d(ano, 11, 15), "Proclamação da República", "nacional", LEI_NACIONAL),
        Feriado(_d(ano, 12, 25), "Natal", "nacional", LEI_NACIONAL),
    ]
    if ano >= 2024:
        lista.append(Feriado(_d(ano, 11, 20), "Dia Nacional de Zumbi e da Consciência Negra", "nacional", "Lei 14.759/2023"))
    return lista


def forenses(ano, federal=False):
    p = pascoa(ano)
    dia = datetime.timedelta
    lista = [
        Feriado(p - dia(48), "Carnaval (segunda-feira)", "forense", "CPC art. 216: sem expediente forense"),
        Feriado(p - dia(47), "Carnaval (terça-feira)", "forense", "CPC art. 216: sem expediente forense"),
        Feriado(p - dia(2), "Sexta-feira Santa", "forense", "CPC art. 216 e Lei 9.093/1995"),
        Feriado(p + dia(60), "Corpus Christi", "forense", "CPC art. 216: sem expediente forense"),
    ]
    if federal:
        lei = "Lei 5.010/1966, art. 62"
        lista += [
            Feriado(p - dia(4), "Quarta-feira Santa", "forense", lei),
            Feriado(p - dia(3), "Quinta-feira Santa", "forense", lei),
            Feriado(_d(ano, 8, 11), "Dia da criação dos cursos jurídicos", "forense", lei),
            Feriado(_d(ano, 11, 1), "Dia de Todos os Santos", "forense", lei),
            Feriado(_d(ano, 12, 8), "Dia da Justiça", "forense", lei),
        ]
    return lista


def judiciario_estadual(ano, uf):
    """Dias sem expediente forense definidos pela lei de organização judiciária do estado (só Justiça estadual)."""
    if uf != "RJ":
        return []
    p = pascoa(ano)
    dia = datetime.timedelta
    lei = "Lei estadual RJ 10.633/2024, art. 83"
    return [
        Feriado(p - dia(46), "Quarta-feira de Cinzas", "forense", f"{lei}, III"),
        Feriado(p - dia(3), "Quinta-feira Santa", "forense", f"{lei}, IV"),
        Feriado(_d(ano, 12, 8), "Dia da Justiça", "forense", f"{lei}, I"),
    ]


# (mês, dia, nome, fundamento). Só feriados com base legal indicada na fonte.
ESTADUAIS = {
    "AC": [
        (1, 22, "Dia do Católico", "Lei estadual 3.137/2016"),
        (1, 23, "Dia do Evangélico", "Lei estadual 1.538/2004"),
        (3, 8, "Dia Internacional da Mulher", "Lei estadual 1.411/2001"),
        (6, 15, "Aniversário do Acre", "Lei estadual 14/1964"),
        (9, 5, "Dia da Amazônia", "Lei estadual 1.526/2004"),
        (11, 17, "Assinatura do Tratado de Petrópolis", "Lei estadual 57/1965"),
    ],
    "AL": [
        (6, 24, "São João", "Lei estadual 5.508/1993"),
        (6, 29, "São Pedro", "Lei estadual 5.509/1993"),
        (9, 16, "Emancipação política de Alagoas", "Decreto estadual 68.782/2019"),
        (11, 30, "Dia do Evangélico", "Lei estadual 7.541/2013"),
    ],
    "AP": [
        (3, 19, "São José", "Lei estadual 667/2002"),
        (5, 15, "Dia de Cabralzinho", "Lei estadual 1.669/2012"),
        (9, 13, "Criação do Território Federal do Amapá", "Constituição do Estado do Amapá"),
    ],
    "AM": [
        (9, 5, "Elevação do Amazonas à categoria de província", "Lei estadual 25/1977"),
        (12, 8, "Nossa Senhora da Conceição", "Lei estadual 4.787/2019"),
    ],
    "BA": [(7, 2, "Independência da Bahia", "Constituição do Estado da Bahia, art. 6º, § 3º")],
    "CE": [
        (3, 19, "São José", "Lei 9.093/1995"),
        (3, 25, "Data Magna do Ceará", "Constituição do Estado do Ceará, art. 18, parágrafo único"),
    ],
    "DF": [(11, 30, "Dia do Evangélico", "Lei distrital 963/1995")],
    "MA": [(7, 28, "Adesão do Maranhão à Independência", "Lei estadual 2.457/1964")],
    "MS": [(10, 11, "Criação do Estado de Mato Grosso do Sul", "Lei estadual 10/1979")],
    "PA": [(8, 15, "Adesão do Pará à Independência", "Lei estadual 5.999/1996")],
    "PB": [(8, 5, "Fundação do Estado da Paraíba", "Lei estadual 3.489/1967")],
    "PE": [(3, 6, "Revolução Pernambucana de 1817", "Lei estadual 13.835/2009")],
    "PI": [(10, 19, "Dia do Piauí", "Lei estadual 176/1937")],
    "RJ": [(4, 23, "Dia de São Jorge", "Lei estadual 5.198/2008")],
    "RN": [(10, 3, "Mártires de Cunhaú e Uruaçu", "Lei estadual 8.913/2006")],
    "RS": [(9, 20, "Revolução Farroupilha", "Constituição do Estado do RS, art. 6º, parágrafo único")],
    "RO": [
        (1, 4, "Criação do Estado de Rondônia", "Lei estadual 2.291/2010"),
        (6, 18, "Dia do Evangélico", "Lei estadual 1.026/2001"),
    ],
    "RR": [(10, 5, "Criação do Estado de Roraima", "Constituição do Estado de Roraima, art. 9º")],
    "SP": [(7, 9, "Revolução Constitucionalista de 1932", "Lei estadual 9.497/1997")],
    "SE": [(7, 8, "Emancipação política de Sergipe", "Constituição do Estado de Sergipe, art. 269")],
    "TO": [
        (9, 8, "Nossa Senhora da Natividade", "Lei estadual 627/1993"),
        (10, 5, "Criação do Estado do Tocantins", "Lei estadual 98/1989"),
    ],
}
# Mato Grosso, Goiás, Minas Gerais e Paraná não têm feriado estadual próprio além dos nacionais na fonte;
# Santa Catarina transfere os seus (11/08 e 25/11) para o domingo seguinte, sem efeito nos prazos.


def estaduais(ano, uf):
    lista = []
    for mes, dia, nome, fundamento in ESTADUAIS.get(uf, ()):
        data = _d(ano, mes, dia)
        # Acre (Lei estadual 2.247/2009): feriado de terça a quinta passa para a sexta, menos o 15/06.
        if uf == "AC" and (mes, dia) != (6, 15) and data.weekday() in (1, 2, 3):
            data += datetime.timedelta(days=4 - data.weekday())
        lista.append(Feriado(data, nome, "estadual", fundamento))
    if uf == "ES":
        lista.append(Feriado(pascoa(ano) + datetime.timedelta(days=8), "Nossa Senhora da Penha", "estadual",
                             "Lei estadual 11.010/2019"))
    return lista


def _vale_para(cadastro, local):
    """O cadastro atinge este processo? (tribunal, estado, município/comarca e fórum/vara)."""
    if cadastro.tribunal and cadastro.tribunal != local.tribunal:
        return False
    if cadastro.uf and cadastro.uf != local.uf:
        return False
    if cadastro.municipio and normalizar(cadastro.municipio) != normalizar(local.municipio):
        return False
    if cadastro.orgao and normalizar(cadastro.orgao) not in normalizar(local.orgao):
        return False
    return True


def _cadastrados(ano, local, tipo):
    from .models import FeriadoCadastrado

    lista = []
    for cadastro in FeriadoCadastrado.objects.filter(ativo=True, tipo=tipo):
        if not _vale_para(cadastro, local):
            continue
        if cadastro.orgao or cadastro.municipio:
            abrangencia = "municipal"
        elif cadastro.uf:
            abrangencia = "estadual"
        else:
            abrangencia = "nacional"
        if cadastro.tribunal:
            abrangencia = "tribunal"
        nome = cadastro.nome if not cadastro.orgao else f"{cadastro.nome} ({cadastro.orgao})"
        for data in cadastro.datas_no_ano(ano):
            lista.append(Feriado(data, nome, abrangencia, cadastro.fundamento))
    return lista


def municipais(ano, local):
    """Dias sem prazo cadastrados para o município/comarca (ou um fórum dele)."""
    return [f for f in _cadastrados(ano, local, "suspensao") if f.abrangencia in ("municipal", "tribunal")]


def extras(ano, local):
    """Todos os dias cadastrados pelo escritório que suspendem prazos neste local."""
    return _cadastrados(ano, local, "suspensao")


def prorrogacoes(ano, local):
    """Dias em que o prazo não pode começar nem vencer (falha de sistema): {data: Feriado}."""
    return {
        f.data: Feriado(f.data, f"{f.nome} — prazo não começa nem vence", "prorrogacao", f.fundamento)
        for f in _cadastrados(ano, local, "prorrogacao")
    }


def suspensao_fim_de_ano(data):
    """CPC art. 220: prazos suspensos de 20 de dezembro a 20 de janeiro, inclusive."""
    return (data.month == 12 and data.day >= 20) or (data.month == 1 and data.day <= 20)


@lru_cache(maxsize=256)
def _fixos(ano, uf, federal, estadual=False):
    datas = {}
    lista = nacionais(ano) + forenses(ano, federal) + estaduais(ano, uf)
    if estadual:
        lista += judiciario_estadual(ano, uf)
    for f in lista:
        datas.setdefault(f.data, f)
    return datas


def feriados_do_ano(ano, local=None):
    """{data: Feriado} com tudo o que não conta como dia útil naquele local (sem a suspensão do CPC)."""
    local = local or Local()
    datas = dict(_fixos(ano, local.uf, local.federal, local.estadual))
    for f in extras(ano, local):
        datas.setdefault(f.data, f)
    return datas


class Calendario:
    """Dias úteis de um local, com cache por ano."""

    def __init__(self, local=None, suspensao=True):
        self.local = local or Local()
        self.suspensao = suspensao
        self._anos = {}
        self._prorrogacoes = {}

    def feriado(self, data):
        if data.year not in self._anos:
            self._anos[data.year] = feriados_do_ano(data.year, self.local)
        return self._anos[data.year].get(data)

    def prorrogacao(self, data):
        if data.year not in self._prorrogacoes:
            self._prorrogacoes[data.year] = prorrogacoes(data.year, self.local)
        return self._prorrogacoes[data.year].get(data)

    def motivo(self, data):
        """Por que o dia não conta (None quando é dia útil)."""
        if data.weekday() >= 5:
            return "fim de semana"
        f = self.feriado(data)
        if f:
            return f.nome
        if self.suspensao and suspensao_fim_de_ano(data):
            return "suspensão de prazos (CPC art. 220)"
        return None

    def dia_util(self, data):
        return self.motivo(data) is None

    def somar(self, inicio, dias):
        """Conta `dias` úteis a partir do dia seguinte a `inicio`. Devolve (vencimento, [Feriado pulado]).

        Prorrogação (indisponibilidade do sistema, CPC art. 224, § 1º): o prazo não começa nem vence
        nesse dia; se ele cai no meio da contagem, conta normalmente.
        """
        data = inicio
        pulados = []
        contados = 0
        while contados < dias:
            data += datetime.timedelta(days=1)
            if data.weekday() >= 5:
                continue
            f = self.feriado(data)
            if f:
                pulados.append(f)
                continue
            if self.suspensao and suspensao_fim_de_ano(data):
                continue
            adiado = self.prorrogacao(data)
            if adiado and (contados == 0 or contados == dias - 1):
                pulados.append(adiado)
                continue
            contados += 1
        return data, pulados


# --- Onde corre o processo ---------------------------------------------------------------------------

# Justiça Estadual (J = 8): código do tribunal no número CNJ, na ordem alfabética das UFs (Res. CNJ 65/2008).
TR_ESTADUAL = {
    "01": "AC", "02": "AL", "03": "AP", "04": "AM", "05": "BA", "06": "CE", "07": "DF", "08": "ES", "09": "GO",
    "10": "MA", "11": "MT", "12": "MS", "13": "MG", "14": "PA", "15": "PB", "16": "PR", "17": "PE", "18": "PI",
    "19": "RJ", "20": "RN", "21": "RS", "22": "RO", "23": "RR", "24": "SC", "25": "SE", "26": "SP", "27": "TO",
}
# Justiça do Trabalho (J = 5): sede de cada TRT.
TR_TRABALHO = {
    "01": "RJ", "02": "SP", "03": "MG", "04": "RS", "05": "BA", "06": "PE", "07": "CE", "08": "PA", "09": "PR",
    "10": "DF", "11": "AM", "12": "SC", "13": "PB", "14": "RO", "15": "SP", "16": "MA", "17": "ES", "18": "GO",
    "19": "AL", "20": "SE", "21": "RN", "22": "PI", "23": "MT", "24": "MS",
}
CAPITAIS = {
    "AC": "Rio Branco", "AL": "Maceió", "AP": "Macapá", "AM": "Manaus", "BA": "Salvador", "CE": "Fortaleza",
    "DF": "Brasília", "ES": "Vitória", "GO": "Goiânia", "MA": "São Luís", "MT": "Cuiabá", "MS": "Campo Grande",
    "MG": "Belo Horizonte", "PA": "Belém", "PB": "João Pessoa", "PR": "Curitiba", "PE": "Recife", "PI": "Teresina",
    "RJ": "Rio de Janeiro", "RN": "Natal", "RS": "Porto Alegre", "RO": "Porto Velho", "RR": "Boa Vista",
    "SC": "Florianópolis", "SP": "São Paulo", "SE": "Aracaju", "TO": "Palmas",
}
# Tribunais superiores que seguem os dias da Lei 5.010/1966 (os TRTs variam: cadastrar na tela Feriados).
SUPERIORES = ("STF", "STJ", "TST")


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", texto).strip()


def _uf_do_tribunal(sigla):
    sigla = re.sub(r"[^A-Z0-9]", "", str(sigla or "").upper())
    if sigla in ("TJDFT", "TJDF"):
        return "DF"
    if sigla.startswith("TJ") and sigla[2:4] in CAPITAIS:
        return sigla[2:4]
    trt = re.fullmatch(r"TRT0?(\d{1,2})", sigla)
    if trt:
        return TR_TRABALHO.get(trt.group(1).zfill(2), "")
    return ""


# Fóruns regionais e centrais da Comarca da Capital (RJ): a vara fica no município do Rio de Janeiro.
REGIONAIS_CAPITAL = {
    "RJ": (
        "regional de bangu", "regional da barra da tijuca", "regional de campo grande",
        "regional da ilha do governador", "regional de jacarepagua", "regional da leopoldina",
        "regional de madureira", "regional do meier", "regional da pavuna", "regional de santa cruz",
        "regional de inhauma", "regional de iraja", "regional da regiao oceanica", "forum central",
    ),
}


def _municipio_no_texto(texto, uf):
    """Comarca citada no órgão/vara: 'Comarca da Capital' ou o nome de um município com feriado cadastrado."""
    alvo = normalizar(texto)
    if not alvo or not uf:
        return ""
    if re.search(r"\bcomarca d[ae] capital\b|\bcapital\b", alvo):
        return CAPITAIS[uf]
    for regional in REGIONAIS_CAPITAL.get(uf, ()):
        if regional == "regional da regiao oceanica":
            continue  # a Região Oceânica é de Niterói
        if regional in alvo:
            return CAPITAIS[uf]
    from .models import FeriadoCadastrado

    nomes = set(FeriadoCadastrado.objects.filter(uf=uf).exclude(municipio="").values_list("municipio", flat=True))
    nomes.add(CAPITAIS[uf])
    for nome in sorted(nomes, key=len, reverse=True):
        if re.search(rf"\b{re.escape(normalizar(nome))}\b", alvo):
            return nome
    return ""


def local_do_processo(numero_cnj="", tribunal="", orgao="", uf="", municipio=""):
    """UF, município e se é Justiça Federal/tribunal superior, a partir do número CNJ, do tribunal e da vara."""
    local = Local(uf=uf, municipio=municipio, orgao=str(orgao or ""))
    digitos = re.sub(r"\D", "", str(numero_cnj or ""))
    sigla = re.sub(r"[^A-Z0-9]", "", str(tribunal or "").upper())
    if len(digitos) == 20:
        justica, tr = digitos[13], digitos[14:16]
        if justica == "8":
            local.uf = local.uf or TR_ESTADUAL.get(tr, "")
            local.estadual = True
        elif justica == "5":
            local.uf = local.uf or TR_TRABALHO.get(tr, "")
            local.tribunal = f"TRT{int(tr)}"
        elif justica in ("1", "3", "4"):  # STF, STJ e Justiça Federal
            local.federal = True
            if justica == "4":
                local.tribunal = f"TRF{int(tr)}"
    local.uf = local.uf or _uf_do_tribunal(sigla)
    if sigla.startswith(("TRF", "JF")) or sigla in SUPERIORES:
        local.federal = True
    if sigla.startswith("TJ") and not local.federal:
        local.estadual = True
    if local.estadual and local.uf:
        local.tribunal = "TJDFT" if local.uf == "DF" else f"TJ{local.uf}"
    local.tribunal = local.tribunal or sigla
    if not local.municipio:
        local.municipio = _municipio_no_texto(orgao, local.uf)
    return local


def local_da_publicacao(publicacao):
    processo = publicacao.processo
    return local_do_processo(
        numero_cnj=(processo.numero_cnj if processo else "") or publicacao.numero_processo,
        tribunal=(processo.tribunal if processo else "") or publicacao.tribunal,
        orgao=" ".join(filter(None, [processo.vara if processo else "", publicacao.orgao])),
    )


# Classes e assuntos que indicam processo penal (contagem em dias corridos, CPP art. 798).
PENAL = re.compile(
    r"\b(acao penal|penal|criminal|crime|inquerito|habeas corpus|execucao da pena|termo circunstanciado|"
    r"juri|contravencao|medidas? protetivas?|maria da penha|transacao penal|carta testemunhavel)\b"
)


def e_penal(publicacao):
    """Processo penal: área Criminal no cadastro ou classe/assunto penal na publicação."""
    from .teor import estruturar_teor

    processo = publicacao.processo
    if processo and processo.area == "criminal":
        return True
    cabecalho = estruturar_teor(publicacao.conteudo or "")["cabecalho"]
    texto = " ".join([publicacao.titulo or "", publicacao.tipo_comunicacao or "", *cabecalho[1:3]])
    return bool(PENAL.search(normalizar(texto)))


@dataclass
class Contagem:
    """As etapas do prazo: disponibilização, publicação, início e vencimento."""

    dias: int
    penal: bool
    publicacao: datetime.date
    inicio: datetime.date
    vencimento: datetime.date
    disponibilizacao: datetime.date = None
    pulados: list = field(default_factory=list)
    prorrogado_de: datetime.date = None


def contar_prazo(calendario, publicacao, dias, penal=False, disponibilizacao=None):
    """Conta o prazo a partir da data de publicação.

    Cível e demais (CPC art. 224 e 219): exclui o dia da publicação; o prazo começa no primeiro dia útil
    seguinte e corre só em dias úteis; inclui o dia do vencimento.
    Penal (CPP art. 798): começa no primeiro dia útil seguinte à publicação (Súmula 310 do STF) e corre em
    dias corridos; o vencimento em dia sem expediente passa para o primeiro dia útil (art. 798, § 3º).
    Nos dois, de 20/12 a 20/01 o prazo fica suspenso (CPC art. 220; CPP art. 798-A).
    """
    dias = max(int(dias), 1)
    um_dia = datetime.timedelta(days=1)
    inicio = publicacao + um_dia
    while not calendario.dia_util(inicio):
        inicio += um_dia
    if not penal:
        vencimento, pulados = calendario.somar(publicacao, dias)
        return Contagem(dias, False, publicacao, inicio, vencimento, disponibilizacao, pulados)

    data, contados = inicio, 1
    while contados < dias:
        data += um_dia
        if calendario.suspensao and suspensao_fim_de_ano(data):
            continue
        contados += 1
    prorrogado_de = None
    if not calendario.dia_util(data):
        prorrogado_de = data
        while not calendario.dia_util(data):
            data += um_dia
    pulados = []
    atual = publicacao + um_dia
    while atual <= data:
        f = calendario.feriado(atual)
        if f and atual.weekday() < 5:
            pulados.append(f)
        atual += um_dia
    return Contagem(dias, True, publicacao, inicio, data, disponibilizacao, pulados, prorrogado_de)


def contar_da_publicacao(publicacao, dias):
    """(Contagem, Local) do prazo de uma publicação, com os feriados do local e o rito (cível ou penal)."""
    local = local_da_publicacao(publicacao)
    contagem = contar_prazo(
        Calendario(local), publicacao.publicada_em, dias, penal=e_penal(publicacao),
        disponibilizacao=publicacao.disponibilizada_em,
    )
    return contagem, local


def descrever_contagem(local, contagem):
    """Texto das etapas do prazo, para as observações e o formulário."""
    etapas = []
    if contagem.disponibilizacao and contagem.disponibilizacao != contagem.publicacao:
        etapas.append(f"Disponibilizada em {contagem.disponibilizacao:%d/%m/%Y}")
        etapas.append(f"publicada em {contagem.publicacao:%d/%m/%Y} (1º dia útil seguinte, CPC art. 224, § 2º)")
    else:
        etapas.append(f"Publicada em {contagem.publicacao:%d/%m/%Y}")
    if contagem.penal:
        etapas.append(
            f"prazo penal de {contagem.dias} dias corridos (CPP art. 798) começa em {contagem.inicio:%d/%m/%Y} "
            "(1º dia útil após a publicação; Súmula 310 do STF)"
        )
    else:
        etapas.append(
            f"prazo de {contagem.dias} dias úteis começa em {contagem.inicio:%d/%m/%Y} "
            "(1º dia útil após a publicação, CPC art. 224, § 3º)"
        )
    texto = "; ".join(etapas) + f" e vence em {contagem.vencimento:%d/%m/%Y}."
    if contagem.prorrogado_de:
        texto += (
            f" O {contagem.dias}º dia caiu em {contagem.prorrogado_de:%d/%m/%Y}, sem expediente: "
            "vencimento passa para o 1º dia útil (CPP art. 798, § 3º)."
        )
    base = "feriados nacionais e forenses"
    if local.uf:
        base += f", do estado ({local.uf})"
    if local.municipio:
        base += f" e do município ({local.municipio}, se cadastrados)"
    if local.federal:
        base += ", Lei 5.010/1966 (Justiça Federal)"
    if local.estadual and judiciario_estadual(contagem.vencimento.year, local.uf):
        base += f", a lei de organização judiciária do {local.uf}"
    if local.tribunal:
        base += f", os atos de suspensão do {local.tribunal} cadastrados"
    texto += f" Considera {base}"
    if contagem.penal:
        texto += (
            " e a suspensão de 20/12 a 20/01 (CPP art. 798-A), que não vale para réu preso, Lei Maria da Penha "
            "e medidas urgentes."
        )
    else:
        texto += " e a suspensão de 20/12 a 20/01 (CPC art. 220)."
    if contagem.pulados:
        texto += " Feriados no período: " + "; ".join(f"{f.data:%d/%m} {f.nome}" for f in contagem.pulados) + "."
    return texto + " Confira atos do tribunal que suspendam o expediente."
