from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.access_control import MANAGER_GROUP, OPERATOR_GROUP, setup_access_groups
from crm.models import Conta
from juridico.models import Prazo, Processo, Tarefa


class AgendaConcentradaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        users = get_user_model().objects
        cls.user = users.create_user("agenda-gerente", password="x")
        cls.user.groups.add(groups[MANAGER_GROUP])
        cls.operador = users.create_user("agenda-operador", password="x")
        cls.operador.groups.add(groups[OPERATOR_GROUP])
        cliente = Conta.objects.create(nome="Cliente Agenda", documento="32132132100")
        cls.processo = Processo.objects.create(
            numero_cnj="0001111-22.2026.8.19.0001", titulo="Ação", cliente=cliente, tribunal="TJRJ",
            responsavel=cls.user,
        )
        hoje = timezone.localdate()
        cls.hoje = hoje
        cls.prazo_vencido = Prazo.objects.create(
            processo=cls.processo, titulo="Contestação", responsavel=cls.user, data_vencimento=hoje - timedelta(days=2)
        )
        cls.prazo_futuro = Prazo.objects.create(
            processo=cls.processo, titulo="Réplica", responsavel=cls.user, data_vencimento=hoje + timedelta(days=5)
        )
        cls.tarefa_hoje = Tarefa.objects.create(
            titulo="Ligar para o cliente", responsavel=cls.user, vencimento=hoje, recorrencia="semanal"
        )
        cls.tarefa_sem_data = Tarefa.objects.create(titulo="Organizar pasta", responsavel=cls.user)

    def setUp(self):
        self.client.force_login(self.user)

    def lista(self, query=""):
        resposta = self.client.get(reverse("agenda") + "?visao=lista" + query)
        self.assertEqual(resposta.status_code, 200)
        return {g["chave"]: [e["titulo"] for e in g["itens"]] for g in resposta.context["pendencias"]}

    def test_menu_so_tem_agenda(self):
        pagina = self.client.get(reverse("agenda"))
        menu = pagina.content.decode()
        self.assertNotIn("Agenda e tarefas", menu)
        self.assertNotIn(f'href="{reverse("record-list", args=["prazos"])}"', menu)
        self.assertNotIn(f'href="{reverse("record-list", args=["tarefas"])}"', menu)
        self.assertIn(f'href="{reverse("agenda")}"', menu)
        self.assertEqual(pagina.context["em_atraso"], 1)

    def test_lista_agrupa_pendencias(self):
        grupos = self.lista()
        self.assertEqual(grupos["atraso"], ["Contestação"])
        self.assertEqual(grupos["hoje"], ["Ligar para o cliente"])
        self.assertEqual(grupos["proximos"], ["Réplica"])
        self.assertEqual(grupos["sem_data"], ["Organizar pasta"])
        self.assertEqual(self.lista("&tipo=prazos"), {"atraso": ["Contestação"], "proximos": ["Réplica"]})
        self.assertEqual(self.lista("&q=r%C3%A9plica"), {"proximos": ["Réplica"]})

    def test_telas_antigas_levam_para_a_agenda(self):
        resposta = self.client.get(reverse("record-list", args=["prazos"]))
        self.assertRedirects(resposta, reverse("agenda") + "?visao=lista&tipo=prazos", fetch_redirect_response=False)
        resposta = self.client.get(reverse("record-list", args=["tarefas"]))
        self.assertRedirects(resposta, reverse("agenda") + "?visao=lista&tipo=tarefas", fetch_redirect_response=False)

    def test_salvar_tarefa_volta_para_a_agenda_na_semana_do_vencimento(self):
        data = self.hoje + timedelta(days=3)
        resposta = self.client.post(
            reverse("record-create", args=["tarefas"]),
            {"titulo": "Nova", "responsavel": self.user.pk, "prioridade": "media", "status": "pendente",
             "vencimento": data.isoformat(), "recorrencia": "nao_repete"},
        )
        self.assertRedirects(
            resposta, reverse("agenda") + f"?visao=semana&data={data.isoformat()}", fetch_redirect_response=False
        )

    def test_concluir_prazo_e_tarefa_recorrente(self):
        voltar = reverse("agenda") + "?visao=lista"
        self.client.post(reverse("agenda-concluir", args=["prazo", self.prazo_vencido.pk]), {"next": voltar})
        self.prazo_vencido.refresh_from_db()
        self.assertEqual(self.prazo_vencido.status, Prazo.Status.CONCLUIDO)

        resposta = self.client.post(
            reverse("agenda-concluir", args=["tarefa", self.tarefa_hoje.pk]), {"next": voltar}, follow=True
        )
        self.assertContains(resposta, "a próxima foi agendada")
        self.assertTrue(Tarefa.objects.filter(titulo="Ligar para o cliente", status="pendente").exists())
        self.assertNotIn("atraso", self.lista())

    def test_excluir_fica_na_tela_de_edicao(self):
        pagina = self.client.get(reverse("record-edit", args=["prazos", self.prazo_futuro.pk]))
        self.assertContains(pagina, reverse("record-delete", args=["prazos", self.prazo_futuro.pk]))

    def test_sem_permissao_nao_conclui(self):
        self.client.force_login(self.operador)
        if self.operador.has_perm("juridico.change_prazo"):
            self.skipTest("o perfil operador pode alterar prazos")
        resposta = self.client.post(reverse("agenda-concluir", args=["prazo", self.prazo_futuro.pk]))
        self.assertEqual(resposta.status_code, 403)
