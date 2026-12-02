from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import TrocaSenhaObrigatoria, exigir_troca_de_senha

User = get_user_model()
SENHA_ADMIN = "Admin-Forte-2026!"


class RedefinirSenhaPeloAdminTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("chefe", "chefe@example.com", SENHA_ADMIN)
        self.operador = User.objects.create_user("operador", "op@example.com", "Antiga-Senha-123")
        self.client.force_login(self.admin)

    def _acao(self, *users):
        return self.client.post(
            reverse("admin:auth_user_changelist"),
            {"action": "redefinir_senha", "_selected_action": [u.pk for u in users]},
        )

    def test_redefinir_gera_senha_provisoria_e_exige_troca(self):
        resposta = self._acao(self.operador)
        self.assertEqual(resposta.status_code, 200)
        _, senha = resposta.context["redefinidos"][0]
        self.assertContains(resposta, senha)
        self.operador.refresh_from_db()
        self.assertTrue(self.operador.check_password(senha))
        self.assertFalse(self.operador.check_password("Antiga-Senha-123"))
        self.assertTrue(TrocaSenhaObrigatoria.objects.filter(user=self.operador).exists())

    def test_nao_redefine_administrador(self):
        outro_admin = User.objects.create_superuser("socio", "socio@example.com", "Socio-Forte-2026!")
        resposta = self._acao(self.operador, outro_admin)
        self.assertEqual(resposta.status_code, 302)
        outro_admin.refresh_from_db()
        self.operador.refresh_from_db()
        self.assertTrue(outro_admin.check_password("Socio-Forte-2026!"))
        self.assertTrue(self.operador.check_password("Antiga-Senha-123"))
        self.assertFalse(TrocaSenhaObrigatoria.objects.exists())

    def test_cadastro_pelo_admin_exige_troca(self):
        resposta = self.client.post(
            reverse("admin:auth_user_add"),
            {
                "username": "novo",
                "usable_password": "true",
                "password1": "Provisoria-Forte-1",
                "password2": "Provisoria-Forte-1",
            },
        )
        self.assertEqual(resposta.status_code, 302, getattr(resposta, "context", None) and resposta.context["adminform"].form.errors)
        novo = User.objects.get(username="novo")
        self.assertTrue(TrocaSenhaObrigatoria.objects.filter(user=novo).exists())

    def test_alterar_senha_pelo_formulario_do_admin_exige_troca(self):
        resposta = self.client.post(
            reverse("admin:auth_user_password_change", args=[self.operador.pk]),
            {"usable_password": "true", "password1": "Nova-Provisoria-9", "password2": "Nova-Provisoria-9"},
        )
        self.assertEqual(resposta.status_code, 302)
        self.assertTrue(TrocaSenhaObrigatoria.objects.filter(user=self.operador).exists())

    def test_admin_trocando_a_propria_senha_nao_fica_obrigado(self):
        resposta = self.client.post(
            reverse("admin:auth_user_password_change", args=[self.admin.pk]),
            {"usable_password": "true", "password1": "Outra-Forte-2026!", "password2": "Outra-Forte-2026!"},
        )
        self.assertEqual(resposta.status_code, 302)
        self.assertFalse(TrocaSenhaObrigatoria.objects.filter(user=self.admin).exists())


class TrocaObrigatoriaNoPrimeiroAcessoTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("operador", "op@example.com", "Provisoria-Forte-1")
        exigir_troca_de_senha(self.user)

    def test_login_leva_para_troca_e_bloqueia_o_resto(self):
        resposta = self.client.post(
            reverse("login"), {"username": "operador", "password": "Provisoria-Forte-1"}
        )
        self.assertRedirects(resposta, reverse("home"), target_status_code=302)
        self.assertRedirects(self.client.get(reverse("home")), reverse("trocar-senha"))
        self.assertRedirects(self.client.get("/app/processos/"), reverse("trocar-senha"))
        pagina = self.client.get(reverse("trocar-senha"))
        self.assertContains(pagina, "Primeiro acesso")

    def test_troca_libera_o_sistema(self):
        self.client.force_login(self.user)
        resposta = self.client.post(
            reverse("trocar-senha"),
            {
                "old_password": "Provisoria-Forte-1",
                "new_password1": "Minha-Senha-Nova-7",
                "new_password2": "Minha-Senha-Nova-7",
            },
        )
        self.assertRedirects(resposta, reverse("home"), fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Minha-Senha-Nova-7"))
        self.assertFalse(TrocaSenhaObrigatoria.objects.exists())
        # A sessão continua válida depois da troca.
        self.assertNotEqual(self.client.get(reverse("home")).status_code, 302)

    def test_nova_senha_igual_a_provisoria_e_recusada(self):
        self.client.force_login(self.user)
        resposta = self.client.post(
            reverse("trocar-senha"),
            {
                "old_password": "Provisoria-Forte-1",
                "new_password1": "Provisoria-Forte-1",
                "new_password2": "Provisoria-Forte-1",
            },
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertTrue(TrocaSenhaObrigatoria.objects.exists())

    def test_senha_recusada_mostra_o_motivo_no_topo(self):
        User.objects.filter(pk=self.user.pk).update(username="teste@teste.com.br")
        self.user.refresh_from_db()
        self.client.force_login(self.user)
        resposta = self.client.post(
            reverse("trocar-senha"),
            {
                "old_password": "Provisoria-Forte-1",
                "new_password1": "teste@123",
                "new_password2": "teste@123",
            },
        )
        self.assertContains(resposta, "A senha não foi trocada.")
        self.assertContains(resposta, "parecida com")
        self.assertContains(resposta, 'aria-invalid="true"')
        self.assertTrue(TrocaSenhaObrigatoria.objects.exists())

    def test_sair_continua_liberado(self):
        self.client.force_login(self.user)
        resposta = self.client.post(reverse("logout"))
        self.assertRedirects(resposta, reverse("login"), fetch_redirect_response=False)

    def test_usuario_sem_pendencia_nao_e_redirecionado(self):
        TrocaSenhaObrigatoria.objects.all().delete()
        self.client.force_login(self.user)
        self.assertNotEqual(self.client.get(reverse("home")).get("Location"), reverse("trocar-senha"))


class PaginaUsuariosTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("chefe", "chefe@example.com", SENHA_ADMIN)
        self.operador = User.objects.create_user(
            "operador", "op@example.com", "Antiga-Senha-123", first_name="Ana"
        )

    def test_lista_usuarios_com_botao_so_para_quem_nao_e_admin(self):
        self.client.force_login(self.admin)
        pagina = self.client.get(reverse("usuarios"))
        self.assertContains(pagina, "operador")
        self.assertContains(pagina, reverse("usuario-redefinir-senha", args=[self.operador.pk]))
        self.assertNotContains(pagina, reverse("usuario-redefinir-senha", args=[self.admin.pk]))
        # Editar continua disponível para todos, administradores inclusive.
        self.assertContains(pagina, reverse("admin:auth_user_change", args=[self.operador.pk]))
        self.assertContains(pagina, reverse("admin:auth_user_change", args=[self.admin.pk]))

    def test_redefinir_mostra_senha_e_exige_troca(self):
        self.client.force_login(self.admin)
        resposta = self.client.post(reverse("usuario-redefinir-senha", args=[self.operador.pk]))
        self.assertEqual(resposta.status_code, 200)
        senha = resposta.context["resultado"]["senha"]
        self.assertContains(resposta, senha)
        self.assertContains(resposta, "Aguardando nova senha")
        self.operador.refresh_from_db()
        self.assertTrue(self.operador.check_password(senha))
        self.assertTrue(TrocaSenhaObrigatoria.objects.filter(user=self.operador).exists())

    def test_nao_redefine_administrador(self):
        self.client.force_login(self.admin)
        resposta = self.client.post(reverse("usuario-redefinir-senha", args=[self.admin.pk]))
        self.assertEqual(resposta.status_code, 403)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password(SENHA_ADMIN))

    def test_get_nao_redefine(self):
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse("usuario-redefinir-senha", args=[self.operador.pk]))
        self.assertEqual(resposta.status_code, 405)
        self.operador.refresh_from_db()
        self.assertTrue(self.operador.check_password("Antiga-Senha-123"))

    def test_quem_nao_e_admin_nao_acessa(self):
        outro = User.objects.create_user("gerente", "g@example.com", "Gerente-Senha-123")
        self.client.force_login(outro)
        self.assertEqual(self.client.get(reverse("usuarios")).status_code, 403)
        resposta = self.client.post(reverse("usuario-redefinir-senha", args=[self.operador.pk]))
        self.assertEqual(resposta.status_code, 403)
        self.operador.refresh_from_db()
        self.assertTrue(self.operador.check_password("Antiga-Senha-123"))
