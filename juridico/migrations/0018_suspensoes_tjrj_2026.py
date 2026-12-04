"""Suspensões de prazo do TJRJ em 2026 (Portal do Conhecimento/SEESC, atualizado em 24/11/2026).

Ficam de fora os dias já cobertos pelas regras do sistema (feriados nacionais e estaduais, Carnaval,
quarta-feira de Cinzas, Semana Santa, Corpus Christi, Dia da Justiça e o recesso de 20/12 a 20/01) e as
suspensões só para algumas partes (AGU 16 a 20/03, INSS 27/01 a 01/02, advogados de Juiz de Fora).
"""

import datetime

from django.db import migrations

TJ = "TJRJ"
CAPITAL = "Rio de Janeiro"


def d(texto):
    dia, mes, ano = (int(p) for p in texto.split("/"))
    return datetime.date(ano, mes, dia)


# (data, até, nome, fundamento, município, fórum/vara, tipo)
ATOS = [
    # Todo o estado
    ("13/02/2026", None, "Carnaval (sexta-feira)", "Ato Executivo TJRJ nº 20, de 03/02/2026", "", "", "suspensao"),
    ("27/02/2026", None, "Chuvas", "Ato Executivo TJRJ nº 60, de 27/02/2026", "", "", "suspensao"),
    ("24/04/2026", None, "Ponto facultativo", "Ato Executivo TJRJ nº 79, de 15/04/2026", "", "", "suspensao"),
    ("05/06/2026", None, "Ponto facultativo", "Ato Executivo TJRJ nº 91, de 28/05/2026", "", "", "suspensao"),
    ("24/06/2026", None, "Copa do Mundo: jogo do Brasil", "Ato Executivo TJRJ nº 96, de 09/06/2026", "", "", "suspensao"),
    ("29/06/2026", None, "Copa do Mundo: jogo do Brasil", "Ato Executivo TJRJ nº 103, de 25/06/2026", "", "", "suspensao"),
    ("29/07/2026", None, "Ventos fortes", "Ato Executivo TJRJ nº 116, de 30/07/2026", "", "", "suspensao"),
    ("07/08/2026", None, "Condições climáticas", "Ato Executivo TJRJ nº 129, de 07/08/2026", "", "", "suspensao"),
    ("11/08/2026", None, "Dia do Advogado", "Ato Executivo TJRJ nº 114, de 29/07/2026", "", "", "suspensao"),
    ("30/10/2026", None, "Dia do Servidor Público (transferido)", "Aviso TJRJ nº 290, de 14/10/2026", "", "", "suspensao"),
    ("12/11/2026", "13/11/2026", "Instabilidade dos serviços Microsoft",
     "Portaria CNJ nº 551, de 13/11/2026; Aviso TJRJ nº 307/2026", "", "", "suspensao"),
    # Prorrogação: o prazo não começa nem vence no dia (sistemas fora do ar)
    ("05/02/2026", None, "Indisponibilidade do DCP e eJUD", "Ato Executivo TJRJ nº 24, de 05/02/2026", "", "", "prorrogacao"),
    ("27/03/2026", None, "Indisponibilidade do DCP e eJUD", "Ato Executivo TJRJ nº 73, de 27/03/2026", "", "", "prorrogacao"),
    ("21/10/2026", None, "Indisponibilidade do eproc", "Ato Executivo TJRJ nº 177, de 21/10/2026", "", "", "prorrogacao"),
    ("29/10/2026", None, "Indisponibilidade do DCP e eJUD", "Ato Executivo TJRJ nº 177, de 03/11/2026", "", "", "prorrogacao"),
    # Comarca da Capital
    ("04/09/2026", None, "Rock in Rio", "Ato Executivo TJRJ nº 159, de 03/09/2026", CAPITAL, "", "suspensao"),
    ("11/09/2026", None, "Rock in Rio", "Ato Executivo TJRJ nº 162, de 10/09/2026", CAPITAL, "", "suspensao"),
    ("08/01/2026", None, "Interrupção no fornecimento de água", "Ato Executivo TJRJ nº 5, de 09/01/2026", CAPITAL,
     "IV Juizado Especial Criminal", "suspensao"),
    ("09/01/2026", None, "Interrupção no fornecimento de água", "Ato Executivo TJRJ nº 4, de 09/01/2026", CAPITAL,
     "Copacabana", "suspensao"),
    ("21/01/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 8, de 22/01/2026", CAPITAL, "Pavuna", "suspensao"),
    ("30/07/2026", None, "Ventos fortes", "Ato Executivo TJRJ nº 119, de 30/07/2026", CAPITAL, "Pavuna", "suspensao"),
    ("31/03/2026", "01/04/2026", "Indisponibilidade do sítio eletrônico", "Ato Executivo TJRJ nº 80/2026", CAPITAL,
     "Campo Grande", "suspensao"),
    ("15/07/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 111, de 17/07/2026", CAPITAL, "Madureira", "suspensao"),
    ("28/10/2026", None, "Indisponibilidade do sítio eletrônico", "Ato Executivo TJRJ nº 182, de 29/10/2026", CAPITAL,
     "Madureira", "suspensao"),
    ("29/04/2026", "30/04/2026", "Transferência das instalações", "Ato Executivo TJRJ nº 83, de 29/04/2026", CAPITAL,
     "12ª Vara de Órfãos e Sucessões", "suspensao"),
    # Niterói — Fórum Regional da Região Oceânica
    ("25/06/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 105, de 26/06/2026", "Niterói", "Região Oceânica", "suspensao"),
    ("30/07/2026", None, "Ventos fortes", "Ato Executivo TJRJ nº 119, de 30/07/2026", "Niterói", "Região Oceânica", "suspensao"),
    # Demais comarcas
    ("23/02/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 40, de 24/02/2026", "Angra dos Reis", "", "suspensao"),
    ("12/06/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 99, de 12/06/2026", "Angra dos Reis", "", "suspensao"),
    ("12/06/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 101, de 18/06/2026", "Arraial do Cabo", "", "suspensao"),
    ("31/07/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 121, de 03/08/2026", "Belford Roxo", "", "suspensao"),
    ("19/11/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 195, de 23/11/2026", "Belford Roxo", "", "suspensao"),
    ("09/11/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 192, de 09/11/2026", "Cabo Frio", "", "suspensao"),
    ("19/10/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 176, de 19/10/2026", "Casimiro de Abreu", "", "suspensao"),
    ("30/07/2026", "31/07/2026", "Energia elétrica", "Ato Executivo TJRJ nº 123, de 31/07/2026", "Duque de Caxias", "", "suspensao"),
    ("27/05/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 94, de 01/06/2026", "Italva", "", "suspensao"),
    ("27/05/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 94, de 01/06/2026", "Cardoso Moreira", "", "suspensao"),
    ("10/06/2026", None, "Interrupção no fornecimento de água", "Ato Executivo TJRJ nº 98, de 11/06/2026", "Itatiaia", "", "suspensao"),
    ("15/01/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 7, de 16/01/2026", "Laje do Muriaé", "", "suspensao"),
    ("30/07/2026", None, "Ventos fortes", "Ato Executivo TJRJ nº 117, de 30/07/2026", "Mesquita", "", "suspensao"),
    ("31/07/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 123, de 31/07/2026", "Mesquita", "", "suspensao"),
    ("19/06/2026", None, "Feriado local", "Ato Executivo TJRJ nº 102, de 18/06/2026", "Natividade", "", "suspensao"),
    ("30/07/2026", None, "Ventos fortes", "Ato Executivo TJRJ nº 117, de 30/07/2026", "Nilópolis", "", "suspensao"),
    ("30/07/2026", None, "Ventos fortes", "Ato Executivo TJRJ nº 117, de 30/07/2026", "Nova Iguaçu", "", "suspensao"),
    ("31/07/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 123, de 31/07/2026", "Nova Iguaçu", "", "suspensao"),
    ("02/02/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 19, de 03/02/2026", "Paraty", "", "suspensao"),
    ("30/07/2026", None, "Ventos fortes", "Ato Executivo TJRJ nº 119, de 30/07/2026", "Paraty", "", "suspensao"),
    ("31/07/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 122, de 31/07/2026", "Paraty", "", "suspensao"),
    ("29/01/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 16, de 30/01/2026", "Paty do Alferes", "", "suspensao"),
    ("30/01/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 18, de 02/02/2026", "Paty do Alferes", "", "suspensao"),
    ("30/07/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 120, de 03/08/2026", "Paty do Alferes", "", "suspensao"),
    ("03/08/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 124, de 03/08/2026", "Pinheiral", "", "suspensao"),
    ("30/07/2026", None, "Ventos fortes", "Ato Executivo TJRJ nº 117, de 30/07/2026", "Queimados", "", "suspensao"),
    ("31/07/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 123, de 31/07/2026", "Queimados", "", "suspensao"),
    ("30/09/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 168, de 01/10/2026", "Resende", "", "suspensao"),
    ("14/08/2026", None, "Indisponibilidade do sistema (1º grau)", "Ato Executivo TJRJ nº 146, de 26/08/2026", "São Gonçalo", "",
     "prorrogacao"),
    ("17/08/2026", None, "Indisponibilidade do sistema (1º grau)", "Ato Executivo TJRJ nº 146, de 26/08/2026", "São Gonçalo", "",
     "prorrogacao"),
    ("29/05/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 93/2026", "São João da Barra", "", "suspensao"),
    ("30/06/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 107/2026", "São João da Barra", "", "suspensao"),
    ("30/07/2026", None, "Ventos fortes", "Ato Executivo TJRJ nº 117, de 30/07/2026", "São João de Meriti", "", "suspensao"),
    ("01/04/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 76, de 06/05/2026", "São José do Vale do Rio Preto", "", "suspensao"),
    ("28/10/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 181, de 29/10/2026", "São José do Vale do Rio Preto", "", "suspensao"),
    ("03/02/2026", None, "Chuvas", "Ato Executivo TJRJ nº 22, de 05/02/2026", "São Sebastião do Alto", "", "suspensao"),
    ("05/02/2026", "06/02/2026", "Chuvas", "Ato Executivo TJRJ nº 25, de 06/02/2026", "São Sebastião do Alto", "", "suspensao"),
    ("27/03/2026", None, "Feriado local (transferido de 25/03)", "Ato Executivo TJRJ nº 72, de 25/03/2026",
     "São Sebastião do Alto", "", "suspensao"),
    ("22/05/2026", None, "Feriado local", "Ato Executivo TJRJ nº 85, de 04/05/2026", "São Sebastião do Alto", "", "suspensao"),
    ("11/03/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 68, de 12/03/2026", "Seropédica", "", "suspensao"),
    ("30/07/2026", None, "Ventos fortes", "Ato Executivo TJRJ nº 117, de 30/07/2026", "Seropédica", "", "suspensao"),
    ("23/06/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 104, de 23/06/2026", "Silva Jardim", "", "suspensao"),
    ("08/07/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 108, de 13/07/2026", "Silva Jardim", "", "suspensao"),
    ("10/08/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 131, de 10/08/2026", "Silva Jardim", "", "suspensao"),
    ("31/08/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 154, de 01/09/2026", "Silva Jardim", "", "suspensao"),
    ("09/11/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 193, de 09/11/2026", "Silva Jardim", "", "suspensao"),
    ("31/08/2026", None, "Energia elétrica", "Ato Executivo TJRJ nº 155/2026", "Teresópolis", "", "suspensao"),
]


def criar(apps, schema_editor):
    Feriado = apps.get_model("juridico", "FeriadoCadastrado")
    # Feriado municipal da Capital (vale para qualquer tribunal no município do Rio de Janeiro).
    Feriado.objects.get_or_create(
        nome="São Sebastião", uf="RJ", municipio=CAPITAL, repeticao="anual", data=datetime.date(2026, 1, 20),
        defaults={"fundamento": "Lei Orgânica do Município do Rio de Janeiro, art. 26"},
    )
    for inicio, fim, nome, fundamento, municipio, orgao, tipo in ATOS:
        Feriado.objects.get_or_create(
            nome=nome, uf="RJ", municipio=municipio, orgao=orgao, tribunal=TJ, repeticao="unica",
            data=d(inicio), data_fim=d(fim) if fim else None, tipo=tipo,
            defaults={"fundamento": fundamento},
        )


class Migration(migrations.Migration):
    dependencies = [("juridico", "0017_suspensoes_tribunal")]
    operations = [migrations.RunPython(criar, migrations.RunPython.noop)]
