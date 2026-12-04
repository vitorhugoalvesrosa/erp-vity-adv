import os
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import Client, TestCase, override_settings
from django_tenants.utils import tenant_context

from clientes.models import Dominio, Escritorio
from clientes.tenancy import schema_inicial, usa_configuracao_do_ambiente
from crm.models import Conta
from erp_vity_adv.settings import _sem_pooler_do_neon
from juridico.models import Processo

OUTRO_HOST = "outro.testserver"
SENHA = "Senha-Forte-Teste-789"


@override_settings(ALLOWED_HOSTS=["testserver", ".testserver"])
class MultiescritorioTests(TestCase):
    """Um segundo escritório no mesmo banco não enxerga os dados do inicial."""

    @classmethod
    def setUpClass(cls):
        cls.inicial = connection.tenant
        connection.set_schema_to_public()
        with mock.patch.dict(os.environ, {"ERP_NOVO_ESCRITORIO_SENHA": SENHA}):
            call_command(
                "novo_escritorio", "outro", nome="Outro Escritório",
                dominio=[OUTRO_HOST], stdout=StringIO(), verbosity=0,
            )
        cls.outro = Escritorio.objects.get(schema_name="outro")
        connection.set_tenant(cls.inicial)
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        connection.set_schema_to_public()
        cls.outro.delete(force_drop=True)
        connection.set_tenant(cls.inicial)

    def _processo(self, titulo, documento="12345678909"):
        User = get_user_model()
        responsavel = User.objects.filter(username="admin").first() or User.objects.create_user(
            "admin", password=SENHA
        )
        cliente = Conta.objects.create(nome="Cliente", documento=documento)
        return Processo.objects.create(
            numero_cnj="0000001-23.2024.8.26.0100", titulo=titulo, tribunal="TJSP",
            cliente=cliente, responsavel=responsavel,
        )

    def test_mesmo_cnj_e_documento_em_escritorios_diferentes(self):
        self._processo("Do inicial")
        with tenant_context(self.outro):
            self._processo("Do outro")
            self.assertEqual(list(Processo.objects.values_list("titulo", flat=True)), ["Do outro"])
        self.assertEqual(list(Processo.objects.values_list("titulo", flat=True)), ["Do inicial"])

    def test_dominio_escolhe_o_escritorio(self):
        self._processo("Do inicial")
        with tenant_context(self.outro):
            self._processo("Do outro")
        client = Client(HTTP_HOST=OUTRO_HOST)
        resposta = client.post("/login/", {"username": "admin", "password": SENHA})
        self.assertEqual(resposta.status_code, 302)
        titulos = [item["titulo"] for item in client.get("/api/juridico/processos/").json()]
        self.assertEqual(titulos, ["Do outro"])
        connection.set_tenant(self.inicial)

    def test_host_desconhecido_nao_abre_nenhum_escritorio(self):
        resposta = Client(HTTP_HOST="nenhum.testserver").get("/login/")
        self.assertEqual(resposta.status_code, 404)
        connection.set_tenant(self.inicial)

    def test_novo_escritorio_cria_admin_e_dominio(self):
        self.assertTrue(Dominio.objects.filter(domain=OUTRO_HOST, tenant=self.outro).exists())
        with tenant_context(self.outro):
            admin = get_user_model().objects.get(username="admin")
            self.assertTrue(admin.is_superuser)
            self.assertTrue(admin.check_password(SENHA))
            self.assertTrue(admin.groups.filter(name="Administrador").exists())

    def test_novo_escritorio_recusa_dominio_em_uso(self):
        with mock.patch.dict(os.environ, {"ERP_NOVO_ESCRITORIO_SENHA": SENHA}):
            with self.assertRaisesMessage(CommandError, "Domínio já usado"):
                call_command("novo_escritorio", "terceiro", nome="X", dominio=[OUTRO_HOST])
        connection.set_tenant(self.inicial)

    @override_settings(
        EMAIL_HOST="smtp.inicial.test", EMAIL_HOST_USER="u", EMAIL_HOST_PASSWORD="p",
        DEFAULT_FROM_EMAIL="inicial@test",
        WHATSAPP_PHONE_ID="123", WHATSAPP_ACCESS_TOKEN="token",
    )
    def test_credenciais_do_ambiente_so_no_escritorio_inicial(self):
        from core.email_config import get_smtp_settings
        from crm.whatsapp import credenciais

        self.assertTrue(usa_configuracao_do_ambiente())
        self.assertTrue(get_smtp_settings().is_configured)
        self.assertTrue(credenciais().pode_enviar)
        with tenant_context(self.outro):
            self.assertFalse(usa_configuracao_do_ambiente())
            self.assertFalse(get_smtp_settings().is_configured)
            self.assertFalse(credenciais().pode_enviar)


class ConfiguracaoTests(TestCase):
    def test_schema_inicial_padrao(self):
        with mock.patch.dict(os.environ, {"ERP_ESCRITORIO_INICIAL_SCHEMA": ""}):
            self.assertEqual(schema_inicial(), "principal")

    def test_troca_pooler_do_neon_pela_conexao_direta(self):
        url = "postgresql://u:s@ep-abc-123-pooler.sa-east-1.aws.neon.tech/db?sslmode=require"
        with self.assertLogs("erp_vity_adv.settings", "WARNING"):
            convertida = _sem_pooler_do_neon(url)
        self.assertEqual(
            convertida, "postgresql://u:s@ep-abc-123.sa-east-1.aws.neon.tech/db?sslmode=require"
        )
        direta = "postgresql://u:s@ep-abc-123.sa-east-1.aws.neon.tech/db"
        self.assertEqual(_sem_pooler_do_neon(direta), direta)


class PainelPublicoTests(TestCase):
    def test_contexto_nao_consulta_tabelas_do_erp_no_schema_publico(self):
        from django.test import RequestFactory

        from core.context_processors import company_profile
        from crm.context_processors import whatsapp

        request = RequestFactory().get("/painel/")
        request.user = get_user_model()(is_superuser=True, is_active=True)
        inicial = connection.tenant
        connection.set_schema_to_public()
        try:
            contexto = company_profile(request)
            self.assertIsNone(contexto["company_profile"])
            self.assertTrue(contexto["painel_publico"])
            self.assertEqual(whatsapp(request), {})
        finally:
            connection.set_tenant(inicial)


@override_settings(ALLOWED_HOSTS=["testserver", ".testserver"])
class PainelPublicoHttpTests(TestCase):
    def test_painel_abre_no_dominio_publico(self):
        from django_tenants.utils import get_public_schema_name

        inicial = connection.tenant
        connection.set_schema_to_public()
        try:
            publico, _ = Escritorio.objects.get_or_create(
                schema_name=get_public_schema_name(), defaults={"nome": "Painel de escritórios"}
            )
            Dominio.objects.get_or_create(domain="painel.testserver", defaults={"tenant": publico})
            get_user_model().objects.create_superuser("painel-root", "p@example.com", SENHA)
            client = Client(HTTP_HOST="painel.testserver")
            client.post("/painel/login/", {"username": "painel-root", "password": SENHA})
            resposta = client.get("/painel/clientes/escritorio/")
            self.assertEqual(resposta.status_code, 200)
            self.assertContains(resposta, "Painel de escritórios")
            self.assertNotContains(resposta, "Voltar ao ERP")
        finally:
            connection.set_tenant(inicial)


class DominiosDoEscritorioInicialTests(TestCase):
    def test_dominio_proprio_soma_ao_do_render(self):
        inicial = connection.tenant
        ambiente = {
            "RENDER_EXTERNAL_HOSTNAME": "erp-teste.onrender.com",
            "ERP_ESCRITORIO_INICIAL_DOMINIOS": "erp.escritorio-teste.com.br",
        }
        connection.set_schema_to_public()
        try:
            from clientes.management.commands.preparar_escritorios import Command

            with mock.patch.dict(os.environ, ambiente):
                escritorio = Command()._garantir_escritorio_inicial(schema_inicial())
            dominios = set(escritorio.domains.values_list("domain", flat=True))
            self.assertTrue({"erp-teste.onrender.com", "erp.escritorio-teste.com.br"} <= dominios)
        finally:
            connection.set_tenant(inicial)


class NomeDoEscritorioInicialTests(TestCase):
    def _preparar(self, **ambiente):
        from clientes.management.commands.preparar_escritorios import Command

        inicial = connection.tenant
        connection.set_schema_to_public()
        try:
            with mock.patch.dict(os.environ, ambiente):
                return Command(stdout=StringIO())._garantir_escritorio_inicial(schema_inicial())
        finally:
            connection.set_tenant(inicial)

    def test_nome_padrao_e_renomeacao(self):
        Escritorio.objects.filter(schema_name=schema_inicial()).update(nome="Escritório principal")
        self.assertEqual(self._preparar(ERP_ESCRITORIO_INICIAL_NOME="").nome, "ERP VITY ADV - Benites Silva")
        self.assertEqual(self._preparar(ERP_ESCRITORIO_INICIAL_NOME="ERP VITY ADV - DEV").nome, "ERP VITY ADV - DEV")
        # Sem a variável, um nome escolhido no painel não é sobrescrito.
        Escritorio.objects.filter(schema_name=schema_inicial()).update(nome="Nome do painel")
        self.assertEqual(self._preparar(ERP_ESCRITORIO_INICIAL_NOME="").nome, "Nome do painel")
