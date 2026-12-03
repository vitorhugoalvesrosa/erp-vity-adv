from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.access_control import MANAGER_GROUP, OPERATOR_GROUP, setup_access_groups
from crm.documentos import checklist, sugerir_categoria
from crm.models import AnexoCliente, Conta
from juridico.models import Processo


class SugerirCategoriaTests(TestCase):
    def test_palavras(self):
        casos = {
            ("RG e CPF", "rg.pdf"): "identidade",
            ("", "CPF_maria.jpg"): "cpf_cnpj",
            ("Comprovante de residência", ""): "residencia",
            ("", "procuracao-assinada.pdf"): "procuracao",
            ("Contrato de honorários", ""): "contrato_honorarios",
            ("", "Contrato Social 2024.pdf"): "atos_societarios",
            ("", "foto.png"): "outro",
            ("", "organograma.pdf"): "outro",  # "rg" dentro de palavra não conta
        }
        for textos, esperado in casos.items():
            with self.subTest(textos=textos):
                self.assertEqual(sugerir_categoria(*textos), esperado)


class GestaoDocumentosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        users = get_user_model().objects
        cls.gerente = users.create_superuser("gd-admin", password="test-password")
        cls.operador = users.create_user("gd-operador", password="test-password")
        cls.operador.groups.add(groups[OPERATOR_GROUP])
        cls.conta = Conta.objects.create(nome="Maria da Silva", documento="52998224725", tipo_pessoa="pf")
        cls.outra = Conta.objects.create(nome="Outra Pessoa", documento="11144477735", tipo_pessoa="pf")
        cls.processo = Processo.objects.create(
            numero_cnj="0000003-02.2025.8.19.0001", titulo="Ação", cliente=cls.conta, tribunal="TJRJ", responsavel=cls.gerente,
        )
        cls.processo_outro = Processo.objects.create(
            numero_cnj="0000004-02.2025.8.19.0001", titulo="Ação", cliente=cls.outra, tribunal="TJRJ", responsavel=cls.gerente,
        )

    def setUp(self):
        self.client.force_login(self.gerente)

    def anexo(self, conta=None, **campos):
        campos.setdefault("nome_arquivo", "arquivo.pdf")
        return AnexoCliente.objects.create(conta=conta or self.conta, conteudo=b"x", tamanho=1, **campos)

    def enviar(self, **dados):
        arquivo = SimpleUploadedFile(dados.pop("nome", "procuracao.pdf"), b"%PDF-1.4", content_type="application/pdf")
        return self.client.post(reverse("cliente-anexo-enviar", args=[self.conta.pk]), {"arquivos": arquivo, **dados})

    def test_envio_detecta_categoria_e_guarda_processo_e_validade(self):
        self.enviar(processo=self.processo.pk, validade="2030-01-31")
        anexo = AnexoCliente.objects.get()
        self.assertEqual(anexo.categoria, "procuracao")
        self.assertEqual(anexo.processo, self.processo)
        self.assertEqual(str(anexo.validade), "2030-01-31")

    def test_envio_com_categoria_escolhida(self):
        self.enviar(categoria="prova", nome="foto.jpg")
        self.assertEqual(AnexoCliente.objects.get().categoria, "prova")

    def test_nao_aceita_processo_de_outro_cliente(self):
        resposta = self.enviar(processo=self.processo_outro.pk)
        self.assertFalse(AnexoCliente.objects.exists())
        self.assertEqual(resposta.status_code, 302)

    def test_checklist(self):
        hoje = timezone.localdate()
        self.anexo(categoria="identidade")
        self.anexo(categoria="procuracao", validade=hoje - timedelta(days=1))
        self.anexo(categoria="residencia", validade=hoje + timedelta(days=10))
        itens = {i["categoria"]: i["situacao"] for i in checklist(self.conta, list(self.conta.anexos.all()))}
        self.assertEqual(
            itens,
            {"identidade": "ok", "cpf_cnpj": "pendente", "residencia": "a_vencer", "procuracao": "vencido", "contrato_honorarios": "pendente"},
        )
        # Uma procuração nova (sem vencimento) resolve a vencida.
        self.anexo(categoria="procuracao")
        itens = {i["categoria"]: i["situacao"] for i in checklist(self.conta, list(self.conta.anexos.all()))}
        self.assertEqual(itens["procuracao"], "ok")

    def test_pagina_do_cliente(self):
        self.anexo(categoria="identidade", descricao="RG da Maria")
        self.anexo(categoria="prova", descricao="Print da conversa", processo=self.processo)
        url = reverse("cliente-documentos", args=[self.conta.pk])
        pagina = self.client.get(url)
        self.assertContains(pagina, "Essenciais para pessoa física")
        self.assertContains(pagina, self.processo.numero_cnj)
        self.assertContains(pagina, 'name="validade"')
        filtrada = self.client.get(url, {"categoria": "prova"})
        self.assertContains(filtrada, "Print da conversa")
        self.assertNotContains(filtrada, "RG da Maria")

    def test_editar_dados_do_anexo(self):
        anexo = self.anexo()
        url = reverse("cliente-anexo-editar", args=[self.conta.pk, anexo.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        resposta = self.client.post(
            url, {"categoria": "residencia", "descricao": "Conta de luz", "processo": self.processo.pk, "validade": "", "voltar": "/app/documentos/?situacao=sem_tipo"}
        )
        self.assertRedirects(resposta, "/app/documentos/?situacao=sem_tipo", fetch_redirect_response=False)
        anexo.refresh_from_db()
        self.assertEqual((anexo.categoria, anexo.descricao, anexo.processo), ("residencia", "Conta de luz", self.processo))

    def test_editar_ignora_voltar_externo(self):
        anexo = self.anexo()
        url = reverse("cliente-anexo-editar", args=[self.conta.pk, anexo.pk])
        self.assertNotContains(self.client.get(url, {"voltar": "javascript:alert(1)"}), "javascript:")
        resposta = self.client.post(url, {"categoria": "outro", "voltar": "https://exemplo.com/"})
        self.assertRedirects(resposta, reverse("cliente-documentos", args=[self.conta.pk]) + "#anexos", fetch_redirect_response=False)

    def test_operador_nao_edita(self):
        anexo = self.anexo()
        self.client.force_login(self.operador)
        self.assertEqual(self.client.get(reverse("cliente-anexo-editar", args=[self.conta.pk, anexo.pk])).status_code, 403)

    def test_central_com_filtros(self):
        hoje = timezone.localdate()
        self.anexo(categoria="procuracao", descricao="Procuração antiga", validade=hoje - timedelta(days=3))
        self.anexo(categoria="identidade", descricao="CNH", validade=hoje + timedelta(days=5))
        self.anexo(conta=self.outra, descricao="Documento da outra")
        url = reverse("documentos-central")
        pagina = self.client.get(url)
        self.assertEqual(pagina.context["kpis"], {"total": 3, "vencidos": 1, "a_vencer": 1, "sem_tipo": 1})
        self.assertContains(pagina, "Documento da outra")
        self.assertEqual([a.descricao for a in self.client.get(url, {"situacao": "vencidos"}).context["page_obj"]], ["Procuração antiga"])
        self.assertEqual([a.descricao for a in self.client.get(url, {"situacao": "a_vencer"}).context["page_obj"]], ["CNH"])
        self.assertEqual([a.descricao for a in self.client.get(url, {"q": "Outra"}).context["page_obj"]], ["Documento da outra"])
        self.assertEqual([a.descricao for a in self.client.get(url, {"categoria": "identidade"}).context["page_obj"]], ["CNH"])

    def test_menu_e_ficha_do_processo(self):
        self.anexo(descricao="Petição inicial", categoria="processual", processo=self.processo)
        self.assertContains(self.client.get(reverse("home")), reverse("documentos-central"))
        self.assertContains(self.client.get(reverse("processo-ai", args=[self.processo.pk])), "Petição inicial")

    def test_operador_ve_a_central(self):
        groups = setup_access_groups()
        gerente = get_user_model().objects.create_user("gd-gerente", password="x")
        gerente.groups.add(groups[MANAGER_GROUP])
        self.client.force_login(gerente)
        self.assertEqual(self.client.get(reverse("documentos-central")).status_code, 200)
