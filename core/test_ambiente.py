from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from crm import whatsapp


class AmbienteDevTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser("amb-admin", "a@example.com", "test-password")

    @override_settings(AMBIENTE_DEV=True)
    def test_faixa_e_prefixo_no_dev(self):
        self.assertContains(self.client.get(reverse("login")), "AMBIENTE DEV")
        self.client.force_login(self.user)
        home = self.client.get(reverse("home"))
        self.assertContains(home, "AMBIENTE DEV")
        self.assertContains(home, "<title>[DEV]")

    def test_producao_sem_faixa(self):
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get(reverse("home")), "AMBIENTE DEV")

    @override_settings(AMBIENTE_DEV=True, DEV_PERMITIR_ENVIOS=False)
    def test_dev_nao_envia_whatsapp(self):
        cred = whatsapp.Credenciais(phone_number_id="1", access_token="t" * 30)
        with self.assertRaisesMessage(whatsapp.WhatsAppError, "ambiente DEV"):
            whatsapp._enviar(cred, "5521988887777", {"type": "text", "text": {"body": "oi"}})

    @override_settings(AMBIENTE_DEV=True, DEV_PERMITIR_ENVIOS=True)
    def test_dev_pode_liberar_envios(self):
        self.assertFalse(whatsapp._envio_bloqueado_no_dev())
