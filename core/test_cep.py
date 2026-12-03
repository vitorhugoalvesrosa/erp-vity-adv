import json
from io import BytesIO
from unittest import mock
from urllib.error import HTTPError, URLError

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from core.access_control import MANAGER_GROUP, setup_access_groups
from core.cep import CepIndisponivel, CepInvalido, consultar_cep
from crm.models import Conta

BRASILAPI = {
    "cep": "01310100",
    "state": "SP",
    "city": "São Paulo",
    "neighborhood": "Bela Vista",
    "street": "Avenida Paulista",
}
VIACEP = {"cep": "01310-100", "logradouro": "Avenida Paulista", "bairro": "Bela Vista", "localidade": "São Paulo", "uf": "SP"}


class _Resposta(BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def resposta(dados):
    return _Resposta(json.dumps(dados).encode())


def http_erro(codigo):
    return HTTPError("https://exemplo", codigo, "erro", {}, None)


class ConsultarCepTests(TestCase):
    def setUp(self):
        cache.clear()

    @mock.patch("core.cep.urlopen")
    def test_viacep(self, urlopen):
        urlopen.return_value = resposta(VIACEP)
        endereco = consultar_cep("01310-100")
        self.assertEqual(endereco["logradouro"], "Avenida Paulista")
        self.assertEqual(endereco["cidade"], "São Paulo")
        self.assertEqual(endereco["uf"], "SP")
        self.assertEqual(endereco["cep"], "01310-100")
        self.assertEqual(endereco["fonte"], "ViaCEP")
        self.assertIn("viacep.com.br/ws/01310100/json/", urlopen.call_args.args[0].full_url)

    @mock.patch("core.cep.urlopen")
    def test_usa_brasilapi_quando_viacep_falha(self, urlopen):
        urlopen.side_effect = [URLError("fora do ar"), resposta(BRASILAPI)]
        endereco = consultar_cep("01310100")
        self.assertEqual(endereco["fonte"], "BrasilAPI")
        self.assertEqual(endereco["bairro"], "Bela Vista")
        self.assertIn("brasilapi.com.br/api/cep/v2/01310100", urlopen.call_args.args[0].full_url)

    @mock.patch("core.cep.urlopen")
    def test_confirma_na_brasilapi_antes_de_dizer_que_nao_existe(self, urlopen):
        urlopen.side_effect = [resposta({"erro": "true"}), resposta(BRASILAPI)]
        self.assertEqual(consultar_cep("01310100")["fonte"], "BrasilAPI")

    @mock.patch("core.cep.urlopen")
    def test_cep_inexistente(self, urlopen):
        urlopen.side_effect = [resposta({"erro": "true"}), http_erro(404)]
        self.assertIsNone(consultar_cep("99999999"))

    @mock.patch("core.cep.urlopen")
    def test_todos_fora_do_ar(self, urlopen):
        urlopen.side_effect = [URLError("x"), http_erro(500)]
        with self.assertRaises(CepIndisponivel):
            consultar_cep("01310100")

    def test_cep_invalido(self):
        with self.assertRaises(CepInvalido):
            consultar_cep("123")

    @mock.patch("core.cep.urlopen")
    def test_guarda_em_cache(self, urlopen):
        urlopen.return_value = resposta(VIACEP)
        consultar_cep("01310100")
        consultar_cep("01310-100")
        self.assertEqual(urlopen.call_count, 1)


class CepViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        cls.user = get_user_model().objects.create_user("cep-gerente", password="test-password")
        cls.user.groups.add(groups[MANAGER_GROUP])

    def setUp(self):
        cache.clear()

    def url(self, cep):
        return reverse("cep-consulta", args=[cep])

    def test_exige_login(self):
        resposta_ = self.client.get(self.url("01310100"))
        self.assertEqual(resposta_.status_code, 302)

    @mock.patch("core.cep.urlopen")
    def test_devolve_endereco(self, urlopen):
        urlopen.return_value = resposta(VIACEP)
        self.client.force_login(self.user)
        dados = self.client.get(self.url("01310100")).json()
        self.assertEqual(dados["logradouro"], "Avenida Paulista")
        self.assertEqual(dados["uf"], "SP")

    @mock.patch("core.cep.urlopen")
    def test_erros(self, urlopen):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url("123")).status_code, 400)
        urlopen.side_effect = [resposta({"erro": True}), http_erro(404)]
        self.assertEqual(self.client.get(self.url("99999999")).status_code, 404)
        urlopen.side_effect = [URLError("x"), URLError("y")]
        resposta_ = self.client.get(self.url("88888888"))
        self.assertEqual(resposta_.status_code, 503)
        self.assertIn("manualmente", resposta_.json()["erro"])

    def test_formularios_ligados_a_consulta(self):
        self.client.force_login(self.user)
        html = self.client.get(reverse("record-create", args=["contas"])).content.decode()
        self.assertIn('data-cep-url="/cep/00000000/"', html)
        self.assertIn("core/cep", html)
        self.assertNotIn("viacep.com.br", html)

    def test_cep_salvo_formatado(self):
        self.client.force_login(self.user)
        self.client.post(
            reverse("record-create", args=["contas"]),
            {
                "tipo_pessoa": "pf", "nome": "Ana", "documento": "12345678901", "status": "lead", "cep": "01310100",
                "email": "ana@exemplo.com", "telefone": "(11) 98888-7777", "endereco": "Av. Paulista, 1000",
                "bairro": "Bela Vista", "cidade": "São Paulo", "uf": "SP", "nacionalidade": "brasileira",
                "estado_civil": "solteira", "profissao": "advogada",
            },
        )
        self.assertEqual(Conta.objects.get(nome="Ana").cep, "01310-100")
