from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.access_control import OPERATOR_GROUP, setup_access_groups
from crm.models import Conta
from juridico.feriados import Calendario, local_do_processo
from juridico.models import FeriadoCadastrado, Prazo, Processo, Publicacao, Tarefa

BANGU = "0006159-89.2021.8.19.0204"


def vence(publicada, dias, numero=BANGU, orgao="", tribunal=""):
    return Calendario(local_do_processo(numero, tribunal=tribunal, orgao=orgao)).somar(publicada, dias)[0]


class SuspensoesTJRJTests(TestCase):
    def test_exemplo_da_publicacao_dia_da_justica(self):
        # Publicada sexta 04/12/2026, 5 dias úteis: 07, (08 Dia da Justiça), 09, 10, 11 e 14/12.
        local = local_do_processo(BANGU, orgao="2ª Vara Cível da Regional de Bangu")
        self.assertEqual((local.tribunal, local.municipio, local.estadual), ("TJRJ", "Rio de Janeiro", True))
        vencimento, pulados = Calendario(local).somar(date(2026, 12, 4), 5)
        self.assertEqual(vencimento, date(2026, 12, 14))
        self.assertEqual([f.nome for f in pulados], ["Dia da Justiça"])

    def test_trt_e_trf_no_rio_nao_seguem_a_lei_do_tjrj(self):
        self.assertEqual(vence(date(2026, 12, 4), 5, "0100123-45.2026.5.01.0001"), date(2026, 12, 11))
        # TRF2 tem o 08/12 pela Lei 5.010/1966, mas não os atos do TJRJ (ex.: 11/08 Dia do Advogado conta).
        self.assertEqual(vence(date(2026, 8, 10), 1, "5001234-56.2026.4.02.5101"), date(2026, 8, 12))
        self.assertEqual(vence(date(2026, 8, 10), 1), date(2026, 8, 12))
        self.assertEqual(vence(date(2026, 12, 4), 5, "5001234-56.2026.4.02.5101"), date(2026, 12, 14))

    def test_carnaval_e_semana_santa_no_tjrj(self):
        # 13/02 (Ato 20), 16 e 17 Carnaval, 18 quarta-feira de Cinzas (Lei 10.633/2024, art. 83, III).
        self.assertEqual(vence(date(2026, 2, 12), 1), date(2026, 2, 19))
        # 02/04 quinta-feira Santa (art. 83, IV) e 03/04 sexta-feira Santa.
        self.assertEqual(vence(date(2026, 4, 1), 1), date(2026, 4, 6))

    def test_atos_de_comarca_e_de_forum_regional(self):
        # 15/07/2026: só a Regional de Madureira (Ato Executivo 111/2026).
        self.assertEqual(vence(date(2026, 7, 14), 1, orgao="1ª Vara Cível da Regional de Madureira"), date(2026, 7, 16))
        self.assertEqual(vence(date(2026, 7, 14), 1, orgao="1ª Vara Cível da Regional de Bangu"), date(2026, 7, 15))
        # 31/07/2026: Paraty (Ato 122), não a Capital.
        self.assertEqual(vence(date(2026, 7, 30), 1, "0801234-56.2026.8.19.0041", orgao="Vara Única da Comarca de Paraty"),
                         date(2026, 8, 3))
        self.assertEqual(vence(date(2026, 7, 30), 1, orgao="Comarca da Capital"), date(2026, 7, 31))

    def test_prorrogacao_so_afasta_inicio_e_vencimento(self):
        # 29/10/2026: DCP e eJUD fora do ar (Ato Executivo 177/2026); 30/10 suspenso; 02/11 Finados.
        self.assertEqual(vence(date(2026, 10, 28), 1), date(2026, 11, 3))   # começaria em 29/10
        self.assertEqual(vence(date(2026, 10, 23), 4), date(2026, 11, 3))   # venceria em 29/10
        self.assertEqual(vence(date(2026, 10, 26), 5), date(2026, 11, 4))   # no meio: conta

    def test_periodo_que_atravessa_o_ano(self):
        recesso = FeriadoCadastrado(nome="Teste", repeticao="unica", data=date(2026, 12, 30), data_fim=date(2027, 1, 2))
        self.assertEqual(recesso.datas_no_ano(2026), [date(2026, 12, 30), date(2026, 12, 31)])
        self.assertEqual(recesso.datas_no_ano(2027), [date(2027, 1, 1), date(2027, 1, 2)])

    def test_atos_de_2026_cadastrados(self):
        atos = FeriadoCadastrado.objects.filter(tribunal="TJRJ")
        self.assertTrue(atos.filter(data=date(2026, 11, 12), data_fim=date(2026, 11, 13)).exists())
        self.assertEqual(atos.filter(tipo="prorrogacao").count(), 6)
        self.assertTrue(FeriadoCadastrado.objects.filter(nome="São Sebastião", municipio="Rio de Janeiro").exists())


class ManutencaoDasProvidenciasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        users = get_user_model().objects
        cls.admin = users.create_superuser("pub-admin", "a@example.com", "Admin-Forte-2026!")
        cls.operador = users.create_user("pub-operador", password="Operador-Forte-2026!")
        cls.operador.groups.add(groups[OPERATOR_GROUP])
        cliente = Conta.objects.create(nome="Cliente providências")
        cls.processo = Processo.objects.create(
            numero_cnj=BANGU, titulo="Cumprimento de sentença", cliente=cliente, tribunal="TJRJ",
            vara="2ª Vara Cível da Regional de Bangu", responsavel=cls.admin,
        )
        cls.pub = Publicacao.objects.create(
            titulo="Intimação", conteudo="no prazo de 5 (cinco) dias", tribunal="TJRJ", processo=cls.processo,
            numero_processo=BANGU, orgao="2ª Vara Cível da Regional de Bangu", publicada_em=date(2026, 12, 4),
        )

    def url(self):
        return reverse("publicacao-ai", args=[self.pub.pk])

    def test_prazo_criado_vence_em_14_12_e_nao_duplica(self):
        self.client.force_login(self.admin)
        self.client.post(self.url(), {"action": "criar_prazo", "dias": "5"})
        self.client.post(self.url(), {"action": "criar_prazo", "dias": "5"}, follow=True)
        self.assertEqual(Prazo.objects.filter(publicacao=self.pub).count(), 1)
        self.assertEqual(Prazo.objects.get(publicacao=self.pub).data_vencimento, date(2026, 12, 14))

    def test_admin_edita_e_exclui_e_volta_para_a_publicacao(self):
        prazo = Prazo.objects.create(
            processo=self.processo, publicacao=self.pub, titulo="Prazo duplicado", responsavel=self.admin,
            data_vencimento=date(2026, 12, 11),
        )
        tarefa = Tarefa.objects.create(titulo="Manifestar", processo=self.processo, publicacao=self.pub, responsavel=self.admin)
        self.client.force_login(self.admin)
        pagina = self.client.get(self.url())
        excluir = reverse("record-delete", args=["prazos", prazo.pk])
        self.assertContains(pagina, excluir)
        self.assertContains(pagina, reverse("record-edit", args=["tarefas", tarefa.pk]))
        resposta = self.client.post(f"{excluir}?next={self.url()}")
        self.assertRedirects(resposta, self.url(), fetch_redirect_response=False)
        self.assertFalse(Prazo.objects.filter(pk=prazo.pk).exists())

    def test_endereco_de_volta_externo_e_ignorado(self):
        prazo = Prazo.objects.create(
            processo=self.processo, publicacao=self.pub, titulo="P", responsavel=self.admin, data_vencimento=date(2026, 12, 14),
        )
        self.client.force_login(self.admin)
        resposta = self.client.post(f"{reverse('record-delete', args=['prazos', prazo.pk])}?next=https://exemplo.com/")
        self.assertEqual(resposta.status_code, 302)
        self.assertNotIn("exemplo.com", resposta["Location"])

    def test_operador_nao_ve_editar_nem_excluir(self):
        prazo = Prazo.objects.create(
            processo=self.processo, publicacao=self.pub, titulo="P", responsavel=self.admin, data_vencimento=date(2026, 12, 14),
        )
        self.client.force_login(self.operador)
        pagina = self.client.get(self.url())
        self.assertEqual(pagina.status_code, 200)
        self.assertNotContains(pagina, reverse("record-delete", args=["prazos", prazo.pk]))
        self.assertEqual(self.client.post(reverse("record-delete", args=["prazos", prazo.pk])).status_code, 403)
