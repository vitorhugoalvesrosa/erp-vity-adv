from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from crm.models import Conta
from juridico import feriados
from juridico.feriados import Calendario, Local, local_do_processo
from juridico.models import FeriadoCadastrado, Prazo, Processo, Publicacao, somar_dias_uteis

User = get_user_model()

# Resposta da BrasilAPI para 2026 (brasilapi.com.br/api/feriados/v1/2026), consultada em 04/12/2026.
BRASILAPI_2026 = [
    ("2026-01-01", "Confraternização mundial"), ("2026-02-16", "Carnaval"), ("2026-02-17", "Carnaval"),
    ("2026-04-03", "Sexta-feira Santa"), ("2026-04-05", "Páscoa"), ("2026-04-21", "Tiradentes"),
    ("2026-05-01", "Dia do trabalho"), ("2026-06-04", "Corpus Christi"), ("2026-09-07", "Independência do Brasil"),
    ("2026-10-12", "Nossa Senhora Aparecida"), ("2026-11-02", "Finados"), ("2026-11-15", "Proclamação da República"),
    ("2026-11-20", "Dia da consciência negra"), ("2026-12-25", "Natal"),
]


class RegrasTests(TestCase):
    def test_pascoa_e_datas_moveis(self):
        self.assertEqual(feriados.pascoa(2026), date(2026, 4, 5))
        self.assertEqual(feriados.pascoa(2027), date(2027, 3, 28))
        moveis = {f.nome: f.data for f in feriados.forenses(2026)}
        self.assertEqual(moveis["Carnaval (terça-feira)"], date(2026, 2, 17))
        self.assertEqual(moveis["Corpus Christi"], date(2026, 6, 4))

    def test_nacionais_e_forenses_batem_com_a_brasilapi(self):
        nossos = {f.data.isoformat() for f in feriados.nacionais(2026) + feriados.forenses(2026)}
        for data, nome in BRASILAPI_2026:
            if nome != "Páscoa":
                self.assertIn(data, nossos, nome)

    def test_estaduais_por_lei(self):
        rj = {f.data: f for f in feriados.estaduais(2026, "RJ")}
        self.assertEqual(rj[date(2026, 4, 23)].fundamento, "Lei estadual 5.198/2008")
        self.assertIn(date(2026, 7, 9), {f.data for f in feriados.estaduais(2026, "SP")})
        # Acre: 23/01/2026 é sexta (fica); 22/01/2026, quinta, vai para a sexta 23/01.
        ac = {f.nome: f.data for f in feriados.estaduais(2026, "AC")}
        self.assertEqual(ac["Dia do Católico"], date(2026, 1, 23))
        self.assertEqual(ac["Aniversário do Acre"], date(2026, 6, 15))
        es = {f.nome: f.data for f in feriados.estaduais(2026, "ES")}
        self.assertEqual(es["Nossa Senhora da Penha"], date(2026, 4, 13))

    def test_local_pelo_numero_cnj_e_tribunal(self):
        self.assertEqual(local_do_processo("0801234-56.2026.8.19.0001").uf, "RJ")
        self.assertEqual(local_do_processo("1000123-45.2026.8.26.0100").uf, "SP")
        trabalho = local_do_processo("0100123-45.2026.5.01.0001")
        self.assertEqual((trabalho.uf, trabalho.federal), ("RJ", False))
        self.assertTrue(local_do_processo("5001234-56.2026.4.02.5101").federal)
        self.assertEqual(local_do_processo(tribunal="TJMG").uf, "MG")
        self.assertEqual(local_do_processo(tribunal="TRT2").uf, "SP")
        capital = local_do_processo("0801234-56.2026.8.19.0001", orgao="1ª Vara Cível da Comarca da Capital")
        self.assertEqual(capital.municipio, "Rio de Janeiro")


class ContagemTests(TestCase):
    def test_pula_feriado_nacional_e_estadual(self):
        # Publicação na sexta 17/04/2026; 21/04 Tiradentes; 23/04 São Jorge (só no RJ).
        self.assertEqual(somar_dias_uteis(date(2026, 4, 17), 5), date(2026, 4, 27))
        vencimento, pulados = Calendario(Local(uf="RJ")).somar(date(2026, 4, 17), 5)
        self.assertEqual(vencimento, date(2026, 4, 28))
        self.assertEqual([f.nome for f in pulados], ["Tiradentes", "Dia de São Jorge"])

    def test_suspensao_de_fim_de_ano(self):
        # 21/12/2026 a 20/01/2027 não correm prazos (CPC art. 220).
        self.assertEqual(somar_dias_uteis(date(2026, 12, 18), 5), date(2027, 1, 27))

    def test_carnaval_e_semana_santa_na_justica_federal(self):
        self.assertEqual(somar_dias_uteis(date(2026, 2, 13), 1), date(2026, 2, 18))
        self.assertEqual(somar_dias_uteis(date(2026, 3, 31), 1), date(2026, 4, 1))
        self.assertEqual(Calendario(Local(federal=True)).somar(date(2026, 3, 31), 1)[0], date(2026, 4, 6))

    def test_municipal_cadastrado_entra_no_calculo(self):
        FeriadoCadastrado.objects.create(
            nome="Aniversário de Niterói", uf="RJ", municipio="Niterói", data=date(2020, 11, 23),
            fundamento="Lei municipal (teste)",
        )
        local = local_do_processo("0801234-56.2026.8.19.0002", orgao="2ª Vara Cível da Comarca de Niteroi")
        self.assertEqual(local.municipio, "Niterói")
        # 20/11 sexta (Consciência Negra); 23/11 segunda (município).
        self.assertEqual(Calendario(local).somar(date(2026, 11, 19), 1)[0], date(2026, 11, 24))
        self.assertEqual(Calendario(Local(uf="RJ")).somar(date(2026, 11, 19), 1)[0], date(2026, 11, 23))

    def test_data_movel_cadastrada(self):
        cadastro = FeriadoCadastrado(nome="Teste", repeticao="pascoa", dias_apos_pascoa=1)
        self.assertEqual(cadastro.data_no_ano(2026), date(2026, 4, 6))
        unica = FeriadoCadastrado(nome="Sistema fora", repeticao="unica", data=date(2026, 5, 5))
        self.assertIsNone(unica.data_no_ano(2027))


class TelasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("chefe", "c@example.com", "Admin-Forte-2026!")

    def setUp(self):
        self.client.force_login(self.admin)

    def test_calendario_mostra_leis_e_exporta(self):
        resposta = self.client.get(reverse("feriados"), {"ano": 2026, "uf": "RJ"})
        self.assertContains(resposta, "Dia de São Jorge")
        self.assertContains(resposta, "Lei estadual 5.198/2008")
        self.assertContains(resposta, "Corpus Christi")
        resposta = self.client.get(reverse("feriados"), {"ano": 2026, "uf": "RJ", "exportar": "pdf"})
        self.assertTrue(resposta.content.startswith(b"%PDF"))

    def test_conferir_com_a_brasilapi(self):
        with mock.patch("core.feriados_views.buscar_brasilapi", return_value=BRASILAPI_2026):
            resposta = self.client.post(reverse("feriados-conferir"), {"ano": 2026}, follow=True)
        self.assertContains(resposta, "conferidos com a BrasilAPI")
        extra = BRASILAPI_2026 + [("2026-12-24", "Véspera de Natal")]
        with mock.patch("core.feriados_views.buscar_brasilapi", return_value=extra):
            resposta = self.client.post(reverse("feriados-conferir"), {"ano": 2026}, follow=True)
        self.assertContains(resposta, "24/12 Véspera de Natal")

    def test_cadastro_pela_lista_generica(self):
        resposta = self.client.post(reverse("record-create", args=["feriados"]), {
            "nome": "São Sebastião", "uf": "RJ", "municipio": "Rio de Janeiro", "repeticao": "anual",
            "data": "2026-01-20", "fundamento": "Lei municipal", "ativo": "on",
        })
        self.assertEqual(resposta.status_code, 302)
        self.assertTrue(FeriadoCadastrado.objects.filter(municipio="Rio de Janeiro").exists())

    def test_prazo_da_publicacao_usa_feriados_do_estado(self):
        cliente = Conta.objects.create(nome="Cliente")
        processo = Processo.objects.create(
            numero_cnj="0801234-56.2026.8.19.0001", titulo="X", cliente=cliente, tribunal="TJRJ", responsavel=self.admin
        )
        pub = Publicacao.objects.create(
            titulo="Intimação", conteudo="Prazo de 5 dias.", tribunal="TJRJ", processo=processo,
            numero_processo=processo.numero_cnj, publicada_em=date(2026, 4, 17), prazo_ia_dias=5,
        )
        self.client.post(reverse("publicacao-tratar", args=[pub.pk]), {"acao": "criar_prazo", "dias": "5"})
        prazo = Prazo.objects.get(publicacao=pub)
        # 21/04 Tiradentes, 23/04 São Jorge e 24/04 prazos suspensos no TJRJ (Ato Executivo 79/2026).
        self.assertEqual(prazo.data_vencimento, date(2026, 4, 29))
        self.assertIn("Dia de São Jorge", prazo.observacoes)
        self.assertIn("Ato Executivo TJRJ nº 79", "".join(f.fundamento for f in feriados.extras(2026, feriados.local_do_processo(
            processo.numero_cnj))))


class RitosTests(TestCase):
    """CPC art. 224 (dias úteis) e CPP art. 798 (dias corridos)."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("chefe2", "c2@example.com", "Admin-Forte-2026!")
        cls.cliente = Conta.objects.create(nome="Cliente")

    def pub(self, area="civel", titulo="Intimação · Procedimento Comum Cível", **extra):
        processo = Processo.objects.create(
            numero_cnj=extra.pop("cnj", "0801234-56.2026.8.19.0001"), titulo="X", cliente=self.cliente,
            tribunal="TJRJ", responsavel=self.admin, area=area,
        )
        dados = {"publicada_em": date(2026, 4, 17), "disponibilizada_em": date(2026, 4, 16), **extra}
        return Publicacao.objects.create(
            titulo=titulo, conteudo="Prazo de 5 dias.", tribunal="TJRJ", processo=processo,
            numero_processo=processo.numero_cnj, **dados,
        )

    def test_civel_tres_etapas(self):
        from juridico.feriados import contar_da_publicacao, descrever_contagem

        contagem, local = contar_da_publicacao(self.pub(), 5)
        # Disponibilizada qui 16/04; publicada sex 17/04; começa seg 20/04; 21/04 e 23/04 (RJ) não contam.
        self.assertFalse(contagem.penal)
        self.assertEqual((contagem.inicio, contagem.vencimento), (date(2026, 4, 20), date(2026, 4, 29)))  # 24/04/2026 suspenso no TJRJ
        texto = descrever_contagem(local, contagem)
        self.assertIn("Disponibilizada em 16/04/2026", texto)
        self.assertIn("começa em 20/04/2026", texto)
        self.assertIn("CPC art. 224", texto)

    def test_penal_em_dias_corridos(self):
        from juridico.feriados import Calendario, contar_prazo, contar_da_publicacao

        contagem, _ = contar_da_publicacao(self.pub(area="criminal"), 5)
        # Começa seg 20/04 (1º dia útil após a publicação) e corre em dias corridos: 20 a 24/04.
        self.assertTrue(contagem.penal)
        self.assertEqual((contagem.inicio, contagem.vencimento), (date(2026, 4, 20), date(2026, 4, 27)))  # 24/04/2026 suspenso no TJRJ
        calendario = Calendario(Local(uf="RJ"))
        # 6 dias terminam no sábado 25/04: vence na segunda 27/04 (CPP art. 798, § 3º).
        seis = contar_prazo(calendario, date(2026, 4, 17), 6, penal=True)
        self.assertEqual((seis.vencimento, seis.prorrogado_de), (date(2026, 4, 27), date(2026, 4, 25)))
        # Suspensão de 20/12 a 20/01 (CPP art. 798-A): publicada 18/12, começa 21/01 e vence 25/01.
        fim_de_ano = contar_prazo(calendario, date(2026, 12, 18), 5, penal=True)
        self.assertEqual((fim_de_ano.inicio, fim_de_ano.vencimento), (date(2027, 1, 21), date(2027, 1, 25)))

    def test_classe_penal_na_publicacao(self):
        from juridico.feriados import e_penal

        self.assertTrue(e_penal(self.pub(titulo="Intimação · Ação Penal - Procedimento Ordinário")))
        self.assertFalse(e_penal(self.pub(cnj="0801234-56.2026.8.19.0002")))

    def test_prazo_penal_criado_pela_publicacao(self):
        self.client.force_login(self.admin)
        pub = self.pub(area="criminal")
        resposta = self.client.post(
            reverse("publicacao-tratar", args=[pub.pk]), {"acao": "criar_prazo", "dias": "5"}, follow=True
        )
        self.assertContains(resposta, "dias corridos")
        prazo = Prazo.objects.get(publicacao=pub)
        self.assertEqual(prazo.data_vencimento, date(2026, 4, 27))  # 24/04/2026 suspenso no TJRJ
        self.assertIn("CPP art. 798", prazo.observacoes)

    def test_publicacao_calculada_pela_disponibilizacao(self):
        from core.forms import PublicacaoForm

        base = {"titulo": "Intimação", "tribunal": "TJRJ", "monitoramento": "OAB", "conteudo": "Texto"}
        form = PublicacaoForm(data={**base, "disponibilizada_em": "2026-04-22"})
        self.assertTrue(form.is_valid(), form.errors)
        # Disponibilizada qua 22/04; 23/04 é São Jorge no RJ: publicada sex 24/04.
        self.assertEqual(form.save().publicada_em, date(2026, 4, 27))  # 24/04/2026 suspenso no TJRJ
        self.assertFalse(PublicacaoForm(data=base).is_valid())
