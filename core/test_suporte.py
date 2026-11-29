import json
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from core import ai
from core.access_control import MANAGER_GROUP, OPERATOR_GROUP, setup_access_groups
from core.models import AIConfiguration, AIUsageLog
from core.secure_storage import encrypt_text
from core.support import ARTIGOS, buscar_artigos

TEST_KEY = Fernet.generate_key().decode()


@override_settings(CONFIG_ENCRYPTION_KEY=TEST_KEY)
class SuporteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        users = get_user_model().objects
        cls.admin = users.create_superuser("sup-admin", "a@example.com", "test-password")
        cls.manager = users.create_user("sup-gerente", password="test-password")
        cls.manager.groups.add(groups[MANAGER_GROUP])
        cls.operator = users.create_user("sup-operador", password="test-password")
        cls.operator.groups.add(groups[OPERATOR_GROUP])

    def setUp(self):
        cache.clear()

    def ligar_ia(self):
        AIConfiguration.objects.create(
            provider=AIConfiguration.Provider.ANTHROPIC,
            model="claude-haiku-5-5",
            api_key_encrypted=encrypt_text("sk-ant-api-test-0000000000000000001234"),
        )

    def test_todo_artigo_aponta_para_uma_tela_que_existe(self):
        for artigo in ARTIGOS:
            with self.subTest(artigo=artigo.id):
                if artigo.url_name:
                    self.assertTrue(artigo.url(), f"rota {artigo.url_name} não existe")

    def test_busca_sem_acento_e_por_permissao(self):
        self.assertEqual(buscar_artigos("como gerar a procuracao?", self.manager)[0].id, "documentos-cliente")
        self.assertEqual(buscar_artigos("registrar pagamento de conta a pagar", self.manager)[0].id, "contas-pagar")
        ids_operador = {a.id for a in buscar_artigos("cores e logo do sistema", self.operator)}
        self.assertNotIn("identidade-visual", ids_operador)
        self.assertIn("identidade-visual", {a.id for a in buscar_artigos("cores e logo do sistema", self.admin)})

    def test_sem_ia_responde_com_artigos(self):
        self.client.force_login(self.manager)
        data = self.client.post(reverse("ajuda-perguntar"), {"pergunta": "Esqueci minha senha"}).json()
        self.assertEqual(data["origem"], "artigos")
        self.assertEqual(data["artigos"][0]["id"], "senha")

        nada = self.client.post(reverse("ajuda-perguntar"), {"pergunta": "xyzw"}).json()
        self.assertEqual(nada["artigos"], [])
        self.assertIn("Falar com um atendente", nada["resposta_html"])

    def test_com_ia_usa_os_artigos_e_guarda_o_historico(self):
        self.ligar_ia()
        self.client.force_login(self.operator)
        respostas = [
            {"resposta": "Abra **Clientes** e clique em “Novo cliente”.", "artigos": ["clientes", "identidade-visual"]},
            {"resposta": "Depois use “Documentos”.", "artigos": ["documentos-cliente"]},
        ]
        with patch.object(ai, "_dispatch", side_effect=[ai.AIResult(text=json.dumps(r), data=r) for r in respostas]) as dispatch:
            primeira = self.client.post(
                reverse("ajuda-perguntar"), {"pergunta": "Como cadastro um cliente?", "pagina": "Processos"}
            ).json()
            self.client.post(reverse("ajuda-perguntar"), {"pergunta": "E a procuração?"})

        self.assertEqual(primeira["origem"], "ia")
        self.assertIn("<strong>Clientes</strong>", primeira["resposta_html"])
        # O operador não tem acesso à Identidade visual: o link não aparece.
        self.assertEqual([a["id"] for a in primeira["artigos"]], ["clientes"])

        system = dispatch.call_args_list[0].args[3]
        self.assertIn("Perfil do usuário: Operador", system)
        self.assertIn("Tela em que ele está: Processos", system)
        segunda = dispatch.call_args_list[1].args[4]
        self.assertEqual([m["role"] for m in segunda], ["user", "assistant", "user"])
        self.assertEqual(AIUsageLog.objects.filter(feature=AIUsageLog.Feature.SUPPORT).count(), 2)

        self.client.post(reverse("ajuda-limpar"))
        self.assertNotIn("suporte_historico", self.client.session)

    def test_recurso_desligado_volta_para_os_artigos(self):
        self.ligar_ia()
        AIConfiguration.objects.update(enable_support=False)
        self.client.force_login(self.manager)
        with patch.object(ai, "_dispatch") as dispatch:
            data = self.client.post(reverse("ajuda-perguntar"), {"pergunta": "contas a pagar"}).json()
        dispatch.assert_not_called()
        self.assertEqual(data["origem"], "artigos")

    def test_limite_de_perguntas(self):
        self.client.force_login(self.manager)
        with patch("core.support_views.LIMITE_PERGUNTAS", 2):
            for _ in range(2):
                self.assertEqual(self.client.post(reverse("ajuda-perguntar"), {"pergunta": "senha"}).status_code, 200)
            self.assertEqual(self.client.post(reverse("ajuda-perguntar"), {"pergunta": "senha"}).status_code, 429)

    def test_pergunta_vazia(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.client.post(reverse("ajuda-perguntar"), {"pergunta": " "}).status_code, 400)

    def test_central_e_botao_em_todas_as_telas(self):
        self.client.force_login(self.manager)
        home = self.client.get(reverse("home"))
        self.assertContains(home, 'id="help-drawer"')
        self.assertContains(home, "data-help-open")
        self.assertContains(home, 'class="vity-launcher"')
        self.assertContains(home, "vity.IA")
        central = self.client.get(reverse("ajuda"), {"q": "publicação"})
        self.assertContains(central, "Publicações")
        self.assertNotContains(self.client.get(reverse("ajuda")), "Logo, cores e fonte do sistema")

    def test_tela_de_entrada_nao_tem_o_painel(self):
        self.assertNotContains(self.client.get(reverse("login")), 'id="help-drawer"')
