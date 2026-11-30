import json
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from core.secure_storage import encrypt_text

from . import whatsapp, whatsapp_qr
from .models import ConversaWhatsApp, MensagemWhatsApp, WhatsAppConfiguration, conectado_por_qrcode

TEST_KEY = Fernet.generate_key().decode()
SENHA = "senha-do-servico-de-qrcode-0123456789"
SERVICO = "https://whatsapp-qr.exemplo.com"


class Resposta:
    def __init__(self, corpo, tipo="application/json"):
        self._corpo = corpo if isinstance(corpo, bytes) else json.dumps(corpo).encode()
        self.headers = {"Content-Type": tipo}

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ServicoFalso:
    """Substitui o serviço deploy/whatsapp-qr e guarda os pedidos feitos pelo ERP."""

    def __init__(self, status="conectado"):
        self.pedidos = []
        self.status = status
        self.contador = 0
        self.entrega = None
        self.entrada = None

    def __call__(self, request, timeout):
        caminho = request.full_url.removeprefix(SERVICO)
        corpo = json.loads(request.data) if request.data else None
        self.pedidos.append({"metodo": request.get_method(), "caminho": caminho, "corpo": corpo,
                             "autorizacao": request.get_header("Authorization")})
        if caminho == "/status":
            return Resposta({"status": self.status, "qr": "data:image/png;base64,AAA" if self.status == "aguardando_qr" else None,
                             "numero": "5521977776666", "nome": "Escritório", "detalhe": "", "entrega": self.entrega,
                             "entrada": self.entrada})
        if caminho in ("/conectar", "/desconectar"):
            return Resposta({"status": "aguardando_qr"})
        if caminho == "/enviar":
            self.contador += 1
            # O WhatsApp confirma o número sem o nono dígito, como acontece com alguns DDDs.
            return Resposta({"id": f"3EB0{self.contador}", "telefone": "552188887777"})
        if caminho == "/lida":
            return Resposta({"ok": True})
        if caminho.startswith("/midia/"):
            return Resposta(b"%PDF-1.4", "application/pdf")
        raise AssertionError(caminho)

    def ultimos(self, caminho):
        return [p for p in self.pedidos if p["caminho"] == caminho]


def payload_mensagem(wamid, corpo, telefone="5521988887777", nome="Maria"):
    return {
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"value": {
            "contacts": [{"wa_id": telefone, "profile": {"name": nome}}],
            "messages": [{"from": telefone, "id": wamid, "timestamp": "1764500000", "type": "text", "text": {"body": corpo}}],
        }}]}],
    }


@override_settings(CONFIG_ENCRYPTION_KEY=TEST_KEY)
class WhatsAppQRCodeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("wa-qr-admin", password="x")

    def setUp(self):
        cache.clear()
        self.config = WhatsAppConfiguration.objects.create(
            provedor=WhatsAppConfiguration.Provedor.QRCODE,
            gateway_url=SERVICO,
            gateway_token_encrypted=encrypt_text(SENHA),
            gateway_token_hint=SENHA[-4:],
            bot_enabled=False,
        )
        self.servico = ServicoFalso()
        patcher = patch.object(whatsapp_qr.urllib.request, "urlopen", self.servico)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client.force_login(self.admin)

    def webhook(self, payload, senha=SENHA):
        return self.client.post(
            reverse("crm-whatsapp-qrcode-webhook"), json.dumps(payload), content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {senha}",
        )

    def test_salvar_pela_tela_criptografa_a_senha(self):
        WhatsAppConfiguration.objects.all().delete()
        resposta = self.client.post(reverse("whatsapp-settings"), {
            "action": "save", "provedor": "qrcode", "gateway_url": f"{SERVICO}/", "gateway_token": SENHA,
            "is_active": "on", "bot_enabled": "on", "welcome_message": "Olá", "handoff_message": "Já chamo",
            "handoff_keywords": "atendente",
        })
        self.assertRedirects(resposta, reverse("whatsapp-settings"))
        config = WhatsAppConfiguration.objects.get()
        self.assertEqual((config.provedor, config.gateway_url), ("qrcode", SERVICO))
        self.assertNotIn(SENHA.encode(), bytes(config.gateway_token_encrypted))
        self.assertEqual(whatsapp.credenciais().gateway_token, SENHA)
        pagina = self.client.get(reverse("whatsapp-settings"))
        self.assertContains(pagina, "Gerar QR code")
        self.assertContains(pagina, reverse("crm-whatsapp-qrcode-webhook"))
        self.assertNotContains(pagina, "Dados para o painel da Meta")

    def test_senha_curta_e_falta_de_endereco_sao_recusadas(self):
        resposta = self.client.post(reverse("whatsapp-settings"), {
            "action": "save", "provedor": "qrcode", "gateway_url": "", "gateway_token": "curta",
            "welcome_message": "Olá", "handoff_message": "Já chamo", "handoff_keywords": "atendente",
        })
        self.assertEqual(set(resposta.context["form"].errors), {"gateway_url", "gateway_token"})

    def test_mensagem_recebida_vira_conversa_sem_janela_de_24h(self):
        self.assertEqual(self.webhook(payload_mensagem("3EB0IN1", "Olá, preciso de ajuda")).status_code, 200)
        conversa = ConversaWhatsApp.objects.get()
        self.assertEqual(conversa.mensagens.get().texto, "Olá, preciso de ajuda")
        self.assertTrue(conectado_por_qrcode())
        self.assertTrue(conversa.janela_aberta)
        self.assertIsNone(conversa.janela_expira_em)
        # Repetida pelo serviço (nova tentativa de entrega): não duplica.
        self.webhook(payload_mensagem("3EB0IN1", "Olá, preciso de ajuda"))
        self.assertEqual(MensagemWhatsApp.objects.count(), 1)

    def test_endereco_sem_barra_final_tambem_recebe(self):
        url = reverse("crm-whatsapp-qrcode-webhook").rstrip("/")
        resposta = self.client.post(url, json.dumps(payload_mensagem("3EB0SEM", "oi")), content_type="application/json",
                                    HTTP_AUTHORIZATION=f"Bearer {SENHA}")
        self.assertEqual(resposta.status_code, 200)
        self.assertTrue(MensagemWhatsApp.objects.filter(provider_message_id="3EB0SEM").exists())

    def test_webhook_recusa_senha_errada_ou_provedor_meta(self):
        self.assertEqual(self.webhook(payload_mensagem("X", "oi"), senha="errada").status_code, 403)
        self.config.provedor = WhatsAppConfiguration.Provedor.META
        self.config.save()
        self.assertEqual(self.webhook(payload_mensagem("X", "oi")).status_code, 403)
        self.assertFalse(MensagemWhatsApp.objects.exists())

    def test_enviar_texto_e_arquivo_pelo_servico(self):
        conversa = whatsapp.abrir_conversa("5521988887777", nome="Maria")
        mensagem = whatsapp.enviar_texto(conversa, "Bom dia!")
        pedido = self.servico.ultimos("/enviar")[0]
        self.assertEqual(pedido["autorizacao"], f"Bearer {SENHA}")
        self.assertEqual(pedido["corpo"], {"telefone": "5521988887777", "texto": "Bom dia!"})
        self.assertEqual((mensagem.status, mensagem.provider_message_id), ("enviada", "3EB01"))
        conversa.refresh_from_db()
        self.assertEqual(conversa.telefone, "552188887777")  # número confirmado pelo WhatsApp

        arquivo = SimpleUploadedFile("peticao.pdf", b"%PDF-1.4 conteudo", content_type="application/pdf")
        whatsapp.enviar_arquivo(conversa, arquivo, legenda="Segue a petição")
        pedido = self.servico.ultimos("/enviar")[1]["corpo"]
        self.assertEqual((pedido["tipo"], pedido["nome"], pedido["texto"]), ("document", "peticao.pdf", "Segue a petição"))
        self.assertEqual(pedido["arquivo"], "JVBERi0xLjQgY29udGV1ZG8=")

    def test_status_de_entrega_e_visto(self):
        conversa = whatsapp.abrir_conversa("5521988887777")
        mensagem = whatsapp.enviar_texto(conversa, "Oi")
        self.webhook({"entry": [{"changes": [{"value": {"statuses": [{"id": mensagem.provider_message_id, "status": "read"}]}}]}]})
        mensagem.refresh_from_db()
        self.assertEqual(mensagem.status, MensagemWhatsApp.Status.LIDA)

        self.webhook(payload_mensagem("3EB0IN9", "Recebi", telefone=conversa.telefone))
        conversa.refresh_from_db()
        whatsapp.marcar_como_lida(conversa)
        self.assertEqual(self.servico.ultimos("/lida")[0]["corpo"], {"telefone": conversa.telefone, "id": "3EB0IN9"})

    def test_baixar_arquivo_recebido(self):
        conteudo, mime = whatsapp.baixar_midia("3EB0DOC")
        self.assertEqual((conteudo, mime), (b"%PDF-1.4", "application/pdf"))

    @override_settings(AMBIENTE_DEV=True, DEV_PERMITIR_ENVIOS=False)
    def test_dev_nao_envia_para_clientes(self):
        conversa = whatsapp.abrir_conversa("5521988887777")
        with self.assertRaisesMessage(whatsapp.WhatsAppError, "bloqueado no ambiente DEV"):
            whatsapp.enviar_texto(conversa, "Oi")
        self.assertEqual(self.servico.ultimos("/enviar"), [])

    def test_tela_gera_qr_code_e_acompanha_a_conexao(self):
        self.servico.status = "aguardando_qr"
        self.client.post(reverse("whatsapp-settings"), {"action": "qr_conectar"})
        self.assertEqual(len(self.servico.ultimos("/conectar")), 1)
        dados = self.client.get(reverse("whatsapp-qrcode-status")).json()
        self.assertEqual((dados["status"], dados["qr"]), ("aguardando_qr", "data:image/png;base64,AAA"))

        self.servico.status = "conectado"
        dados = self.client.get(reverse("whatsapp-qrcode-status")).json()
        self.assertEqual((dados["status"], dados["numero"]), ("conectado", "+55 (21) 97777-6666"))
        self.config.refresh_from_db()
        self.assertTrue(self.config.last_test_ok)
        self.assertEqual(self.config.display_phone_number, "+55 (21) 97777-6666")

    def test_aviso_de_desconexao_vindo_do_celular(self):
        self.webhook({"evento": "conexao", "status": "desconectado"})
        self.config.refresh_from_db()
        self.assertFalse(self.config.last_test_ok)
        self.assertIn("Gere um novo QR code", self.config.last_test_message)

    def test_testar_conexao_sem_celular_conectado(self):
        self.servico.status = "desconectado"
        with self.assertRaisesMessage(whatsapp.WhatsAppError, "o celular não está conectado"):
            whatsapp.testar_conexao(whatsapp.credenciais())

    def test_senha_recusada_pelo_servico_vira_mensagem_clara(self):
        erro = HTTPError(SERVICO, 401, "Unauthorized", {}, BytesIO(b'{"erro": "Token inv\\u00e1lido."}'))
        with patch.object(whatsapp_qr.urllib.request, "urlopen", side_effect=erro):
            with self.assertRaisesMessage(whatsapp_qr.ErroGateway, "recusou a senha"):
                whatsapp_qr.status(whatsapp.credenciais())

    def test_status_so_para_administrador(self):
        usuario = get_user_model().objects.create_user("wa-qr-comum", password="x")
        self.client.force_login(usuario)
        self.assertEqual(self.client.get(reverse("whatsapp-qrcode-status")).status_code, 403)


@override_settings(CONFIG_ENCRYPTION_KEY=TEST_KEY)
class TelaDoQRCodeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("wa-qr-tela", password="x")

    def setUp(self):
        cache.clear()
        self.servico = ServicoFalso(status="aguardando_qr")
        patcher = patch.object(whatsapp_qr.urllib.request, "urlopen", self.servico)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client.force_login(self.admin)

    def test_navegador_nao_preenche_com_o_login_do_erp(self):
        pagina = self.client.get(reverse("whatsapp-settings")).content.decode()
        self.assertIn('autocomplete="new-password"', pagina)
        self.assertIn('autocomplete="url"', pagina)
        self.assertIn("O QR code aparece depois de salvar", pagina)
        self.assertIn("Salvar e gerar QR code", pagina)

    def test_salvar_e_gerar_qr_code_de_uma_vez(self):
        resposta = self.client.post(reverse("whatsapp-settings"), {
            "action": "save_conectar", "provedor": "qrcode", "gateway_url": SERVICO, "gateway_token": SENHA,
            "is_active": "on", "welcome_message": "Olá", "handoff_message": "Já chamo", "handoff_keywords": "atendente",
        })
        self.assertRedirects(resposta, reverse("whatsapp-settings") + "#qrcode", fetch_redirect_response=False)
        self.assertEqual(len(self.servico.ultimos("/conectar")), 1)
        pagina = self.client.get(reverse("whatsapp-settings"))
        self.assertContains(pagina, 'id="qrcode"')
        self.assertNotContains(pagina, "O QR code aparece depois de salvar")

    def test_endereco_errado_nao_salva_e_explica(self):
        resposta = self.client.post(reverse("whatsapp-settings"), {
            "action": "save_conectar", "provedor": "qrcode", "gateway_url": "admin", "gateway_token": "senhadoerp12",
            "welcome_message": "Olá", "handoff_message": "Já chamo", "handoff_keywords": "atendente",
        })
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(set(resposta.context["form"].errors), {"gateway_url", "gateway_token"})
        self.assertFalse(WhatsAppConfiguration.objects.exists())
        self.assertEqual(self.servico.ultimos("/conectar"), [])


@override_settings(CONFIG_ENCRYPTION_KEY=TEST_KEY)
class DiagnosticoDaEntregaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("wa-qr-diag", password="x")

    def setUp(self):
        cache.clear()
        WhatsAppConfiguration.objects.create(
            provedor="qrcode", gateway_url=SERVICO, gateway_token_encrypted=encrypt_text(SENHA),
        )
        self.servico = ServicoFalso(status="conectado")
        patcher = patch.object(whatsapp_qr.urllib.request, "urlopen", self.servico)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client.force_login(self.admin)

    def diagnostico(self, **entrega):
        self.servico.entrega = {"erpConfigurado": True, "naFila": 0, "recebidas": 0, "ultimoErro": "", **entrega}
        return self.client.get(reverse("whatsapp-qrcode-status")).json()["entrega"]

    def test_explica_cada_situacao(self):
        certo = "http://testserver" + reverse("crm-whatsapp-qrcode-webhook")
        self.assertIn("sem ERP_WEBHOOK_URL", self.diagnostico(erpWebhookUrl="")["texto"])
        self.assertIn("diferente", self.diagnostico(erpWebhookUrl="https://outro/api/")["texto"])
        self.assertIn("diferente", self.diagnostico(erpWebhookUrl=certo.rstrip("/"))["texto"])
        erro = self.diagnostico(erpWebhookUrl=certo, naFila=3, ultimoErro="O ERP recusou a senha (HTTP 403)")
        self.assertEqual(erro["ok"], False)
        self.assertIn("3 mensagem(ns) aguardando", erro["texto"])
        self.assertIn("OUTRO celular", self.diagnostico(erpWebhookUrl=certo)["texto"])
        self.assertIn("não entregou nenhuma mensagem", self.diagnostico(erpWebhookUrl=certo)["texto"])
        self.assertEqual(self.diagnostico(erpWebhookUrl=certo, recebidas=5)["ok"], True)

    def test_explica_mensagens_ignoradas_pelo_servico(self):
        certo = "http://testserver" + reverse("crm-whatsapp-qrcode-webhook")
        self.servico.entrega = {"erpWebhookUrl": certo, "naFila": 0, "recebidas": 0, "ultimoErro": ""}
        self.servico.entrada = {"eventos": 2, "ignoradas": {"naoDecifrada": 2, "propria": 0}, "ultimaIgnorada": "naoDecifrada (notify)"}
        dados = self.client.get(reverse("whatsapp-qrcode-status")).json()["entrega"]
        self.assertEqual(dados["ok"], False)
        self.assertIn("2 não puderam ser decifradas", dados["texto"])

    def test_servico_antigo_sem_diagnostico(self):
        self.servico.entrega = None
        self.assertIn("Atualize o serviço", self.client.get(reverse("whatsapp-qrcode-status")).json()["entrega"]["texto"])
