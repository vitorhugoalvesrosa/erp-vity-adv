from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.access_control import OPERATOR_GROUP, setup_access_groups
from crm.models import Conta
from juridico.ai import criar_tarefa_sugerida
from juridico.models import Prazo, Processo, Publicacao, Tarefa


class PublicacaoProvidenciaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        users = get_user_model().objects
        cls.gerente = users.create_superuser("pub-admin", password="test-password")
        cls.responsavel = users.create_user("pub-advogada", password="test-password", first_name="Carla")
        cls.operador = users.create_user("pub-operador", password="test-password")
        cls.operador.groups.add(groups[OPERATOR_GROUP])
        cls.cliente = Conta.objects.create(nome="Cliente", documento="52998224725")
        cls.processo = Processo.objects.create(
            numero_cnj="0000001-02.2025.8.19.0001", titulo="Ação de cobrança", cliente=cls.cliente,
            tribunal="TJRJ", responsavel=cls.responsavel,
        )
        cls.outro = Processo.objects.create(
            numero_cnj="0000002-02.2025.8.19.0001", titulo="Outra ação", cliente=cls.cliente,
            tribunal="TJRJ", responsavel=cls.responsavel,
        )

    def setUp(self):
        self.publicacao = Publicacao.objects.create(
            processo=self.processo, monitoramento="OAB 1234", tribunal="TJRJ", titulo="Intimação para manifestação",
            conteudo="Fica a parte intimada para se manifestar em 15 dias.", publicada_em=date(2025, 3, 10),
        )
        self.client.force_login(self.gerente)

    def url(self, tipo="tarefa", publicacao=None):
        return reverse("publicacao-providencia", args=[(publicacao or self.publicacao).pk]) + f"?tipo={tipo}"

    def test_formulario_vem_preenchido(self):
        response = self.client.get(self.url())
        form = response.context["form"]
        self.assertEqual(form.initial["processo"], self.processo.pk)
        self.assertEqual(form.initial["responsavel"], self.responsavel.pk)
        self.assertEqual(form.initial["titulo"], "Tratar publicação: Intimação para manifestação")
        # A descrição vem em branco (campo novo); o teor fica no alto da página, só para consulta.
        self.assertEqual(form.initial["descricao"], "")
        self.assertContains(response, "se manifestar em 15 dias")
        self.assertEqual(form.initial["prioridade"], Tarefa.Prioridade.ALTA)

    def test_usa_sugestao_da_ia_quando_existe(self):
        self.publicacao.providencia_ia = "Apresentar manifestação"
        self.publicacao.prazo_ia_dias = 15
        self.publicacao.urgente_ia = True
        self.publicacao.save()
        form = self.client.get(self.url()).context["form"]
        self.assertEqual(form.initial["titulo"], "Apresentar manifestação")
        # 15 dias úteis a partir do dia seguinte à publicação (segunda, 10/03/2025).
        self.assertEqual(form.initial["vencimento"], date(2025, 3, 31))
        self.assertEqual(form.initial["prioridade"], Tarefa.Prioridade.URGENTE)
        self.assertEqual(self.client.get(self.url("prazo")).context["form"].initial["data_vencimento"], date(2025, 3, 31))

    def test_cria_tarefa_vinculada_e_marca_tratada(self):
        resposta = self.client.post(
            self.url(),
            {
                "processo": self.processo.pk, "titulo": "Manifestar", "descricao": "x", "responsavel": self.responsavel.pk,
                "prioridade": "alta", "status": "pendente", "vencimento": "2025-03-25", "recorrencia": "nao_repete", "pub-marcar_tratada": "on",
            },
        )
        self.assertRedirects(resposta, reverse("publicacao-ai", args=[self.publicacao.pk]))
        tarefa = Tarefa.objects.get(titulo="Manifestar")
        self.assertEqual((tarefa.publicacao, tarefa.processo), (self.publicacao, self.processo))
        self.publicacao.refresh_from_db()
        self.assertTrue(self.publicacao.processada)
        self.assertIsNotNone(self.publicacao.tratada_em)
        detalhe = self.client.get(reverse("publicacao-ai", args=[self.publicacao.pk]))
        self.assertContains(detalhe, "Tarefa: Manifestar")

    def test_sem_marcar_tratada_continua_pendente(self):
        self.client.post(
            self.url(),
            {"processo": self.processo.pk, "titulo": "Ler", "responsavel": self.responsavel.pk, "prioridade": "media", "status": "pendente", "recorrencia": "nao_repete"},
        )
        self.publicacao.refresh_from_db()
        self.assertFalse(self.publicacao.processada)

    def test_cria_prazo_e_vincula_processo_a_publicacao_sem_processo(self):
        solta = Publicacao.objects.create(
            monitoramento="OAB 1234", tribunal="TJRJ", titulo="Sentença", conteudo="...", publicada_em=date(2025, 3, 11)
        )
        form = self.client.get(self.url("prazo", solta)).context["form"]
        self.assertIsNone(form.initial["processo"])
        self.assertEqual(form.initial["responsavel"], self.gerente.pk)
        resposta = self.client.post(
            self.url("prazo", solta),
            {"processo": self.outro.pk, "titulo": "Apelação", "responsavel": self.responsavel.pk,
             "data_vencimento": "2025-04-01", "status": "aberto"},
            follow=True,
        )
        self.assertContains(resposta, "publicação vinculada ao processo")
        prazo = Prazo.objects.get(titulo="Apelação")
        self.assertEqual(prazo.publicacao, solta)
        solta.refresh_from_db()
        self.assertEqual(solta.processo, self.outro)

    def test_prazo_e_tarefa_sem_processo_vinculam_ao_cadastrar_o_processo(self):
        numero = "0809999-11.2026.8.19.0001"
        solta = Publicacao.objects.create(
            monitoramento="x", tribunal="TJRJ", titulo="Edital", conteudo="...", publicada_em=date(2025, 3, 11),
            numero_processo=numero,
        )
        detalhe = self.client.get(reverse("publicacao-ai", args=[solta.pk]))
        self.assertContains(detalhe, "podem ser criados agora e vinculados ao processo depois")
        resposta = self.client.post(
            self.url("prazo", solta),
            {"titulo": "Prazo", "responsavel": self.responsavel.pk, "data_vencimento": "2025-04-01", "status": "aberto"},
            follow=True,
        )
        self.assertContains(resposta, "sem processo vinculado")
        self.client.post(
            self.url("tarefa", solta),
            {"titulo": "Ligar para o cliente", "responsavel": self.responsavel.pk, "prioridade": "alta",
             "status": "pendente", "recorrencia": "nao_repete"},
        )
        prazo = Prazo.objects.get(publicacao=solta)
        tarefa = Tarefa.objects.get(publicacao=solta)
        self.assertIsNone(prazo.processo)
        self.assertIsNone(tarefa.processo)

        # Ao cadastrar o processo, a publicação, o prazo e a tarefa passam a apontar para ele.
        self.client.post(reverse("record-create", args=["processos"]), {
            "numero_cnj": numero, "titulo": "Novo", "cliente": self.cliente.pk, "tribunal": "TJRJ",
            "area": "civel", "status": "ativo", "responsavel": self.responsavel.pk, "valor_causa": "0",
        })
        processo = Processo.objects.get(numero_cnj=numero)
        prazo.refresh_from_db()
        tarefa.refresh_from_db()
        solta.refresh_from_db()
        self.assertEqual((solta.processo, prazo.processo, tarefa.processo), (processo, processo, processo))

    def test_operador_nao_cria(self):
        self.client.force_login(self.operador)
        self.assertEqual(self.client.get(self.url()).status_code, 403)

    def test_lista_de_publicacoes_tem_atalho(self):
        self.assertContains(self.client.get(reverse("record-list", args=["publicacoes"])), self.url())

    def test_tarefa_sugerida_pela_ia_tambem_fica_vinculada(self):
        self.publicacao.resumo_ia = "Resumo"
        tarefa = criar_tarefa_sugerida(self.publicacao, self.responsavel)
        self.assertEqual(tarefa.publicacao, self.publicacao)
        self.assertEqual(tarefa.vencimento, None)
        self.assertEqual(list(self.publicacao.tarefas.all()), [tarefa])
