from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from crm.models import Conta
from core.access_control import MANAGER_GROUP, setup_access_groups
from .models import Audiencia, Processo


class JuridicoAudienciaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        cls.manager = get_user_model().objects.create_user(
            username="audience-manager",
            password="test-password",
            is_staff=True,
        )
        cls.manager.groups.add(groups[MANAGER_GROUP])
        cls.conta = Conta.objects.create(
            nome="Cliente Audiência",
            documento="12345678901",
            tipo_pessoa=Conta.TipoPessoa.PF,
        )
        cls.processo = Processo.objects.create(
            numero_cnj="0000001-00.2026.8.19.0001",
            titulo="Audiência cível",
            cliente=cls.conta,
            tribunal="TJRJ",
            responsavel=cls.manager,
        )

    def test_api_cria_audiencia(self):
        client = APIClient()
        client.force_authenticate(user=self.manager)
        response = client.post(
            "/api/juridico/audiencias/",
            {
                "processo": self.processo.pk,
                "titulo": "Audiência de conciliação",
                "data_hora": "2026-12-10T14:30:00-03:00",
                "modalidade": "videoconferencia",
                "local": "https://videojuridico.example.com/sala",
                "responsavel": self.manager.pk,
                "status": "agendada",
                "observacoes": "",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(
            Audiencia.objects.filter(
                processo=self.processo,
                titulo="Audiência de conciliação",
            ).exists()
        )


class TarefaRecorrenciaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        cls.user = get_user_model().objects.create_user(
            username="tarefa-recorrente", password="test-password", is_staff=True
        )
        cls.user.groups.add(groups[MANAGER_GROUP])

    def _tarefa(self, recorrencia, vencimento, **extra):
        from .models import Tarefa

        return Tarefa.objects.create(
            titulo="Conferir publicações",
            responsavel=self.user,
            recorrencia=recorrencia,
            vencimento=vencimento,
            **extra,
        )

    def test_proxima_data_por_tipo(self):
        import datetime

        from .models import Tarefa

        hoje = datetime.date(2026, 1, 1)
        sexta = datetime.date(2026, 1, 30)
        casos = [
            (Tarefa.Recorrencia.DIAS_UTEIS, sexta, datetime.date(2026, 2, 2)),  # pula o fim de semana
            (Tarefa.Recorrencia.DIAS_UTEIS, datetime.date(2026, 1, 27), datetime.date(2026, 1, 28)),
            (Tarefa.Recorrencia.SEMANAL, sexta, datetime.date(2026, 2, 6)),
            (Tarefa.Recorrencia.MENSAL, datetime.date(2026, 1, 31), datetime.date(2026, 2, 28)),
            (Tarefa.Recorrencia.MENSAL, datetime.date(2026, 12, 15), datetime.date(2027, 1, 15)),
        ]
        for recorrencia, vencimento, esperado in casos:
            tarefa = Tarefa(recorrencia=recorrencia, vencimento=vencimento)
            self.assertEqual(tarefa.proxima_data(hoje=hoje), esperado, recorrencia)

    def test_atrasada_gera_proxima_a_partir_de_hoje(self):
        import datetime

        from .models import Tarefa

        tarefa = Tarefa(recorrencia=Tarefa.Recorrencia.SEMANAL, vencimento=datetime.date(2026, 1, 2))
        self.assertEqual(
            tarefa.proxima_data(hoje=datetime.date(2026, 1, 20)), datetime.date(2026, 1, 23)
        )

    def test_respeita_data_final(self):
        import datetime

        from .models import Tarefa

        tarefa = Tarefa(
            recorrencia=Tarefa.Recorrencia.MENSAL,
            vencimento=datetime.date(2026, 3, 10),
            recorrencia_fim=datetime.date(2026, 4, 1),
        )
        self.assertIsNone(tarefa.proxima_data(hoje=datetime.date(2026, 3, 1)))

    def test_concluir_no_quadro_cria_proxima_uma_vez(self):
        import datetime

        from django.utils import timezone

        from .models import Tarefa

        hoje = timezone.localdate()
        tarefa = self._tarefa(Tarefa.Recorrencia.SEMANAL, hoje)
        self.client.force_login(self.user)
        url = f"/tarefas/{tarefa.pk}/mover/"
        self.client.post(url, {"status": "concluida"})
        self.client.post(url, {"status": "pendente"})
        self.client.post(url, {"status": "concluida"})
        proximas = Tarefa.objects.exclude(pk=tarefa.pk)
        self.assertEqual(proximas.count(), 1)
        proxima = proximas.get()
        self.assertEqual(proxima.vencimento, hoje + datetime.timedelta(weeks=1))
        self.assertEqual(proxima.status, Tarefa.Status.PENDENTE)
        self.assertEqual(proxima.recorrencia, Tarefa.Recorrencia.SEMANAL)

    def test_tarefa_sem_recorrencia_nao_gera_outra(self):
        from django.utils import timezone

        from .models import Tarefa

        tarefa = self._tarefa(Tarefa.Recorrencia.NAO_REPETE, timezone.localdate())
        tarefa.status = Tarefa.Status.CONCLUIDA
        tarefa.save()
        self.assertEqual(Tarefa.objects.count(), 1)

    def test_formulario_exige_vencimento_para_repetir(self):
        from core.forms import TarefaForm

        form = TarefaForm(
            data={
                "titulo": "Rotina",
                "responsavel": self.user.pk,
                "prioridade": "media",
                "status": "pendente",
                "recorrencia": "dias_uteis",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("vencimento", form.errors)
