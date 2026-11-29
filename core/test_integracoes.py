"""Cobrança bancária (Asaas), taxas do cartão, DataJud nacional, Autentique, ICP-Brasil, jurisprudência e integrações."""

import datetime
import json
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from unittest import mock

from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from reportlab.pdfgen import canvas

from core.access_control import MANAGER_GROUP, OPERATOR_GROUP, setup_access_groups
from core.models import IntegracaoAPI
from crm.models import Conta, Proposta
from financeiro import cobranca as servico
from financeiro.models import (
    Cobranca,
    ComissaoParceiro,
    ConfiguracaoCobranca,
    ContaPagar,
    ContaReceber,
    PedidoVenda,
    TaxaCartao,
)
from juridico import autentique, datajud
from juridico.assinatura_icp import assinar_pdf
from juridico.models import Advogado, DocumentoAssinatura, Movimentacao, Processo

CHAVE = Fernet.generate_key().decode()


class Resposta:
    def __init__(self, dados, bruto=None):
        self._corpo = bruto if bruto is not None else json.dumps(dados).encode()

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def pdf_simples():
    buffer = BytesIO()
    c = canvas.Canvas(buffer)
    c.drawString(100, 750, "Procuração")
    c.save()
    return buffer.getvalue()


@override_settings(CONFIG_ENCRYPTION_KEY=CHAVE)
class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        users = get_user_model().objects
        cls.admin = users.create_superuser("admin-int", "admin@example.com", "x")
        cls.manager = users.create_user("gerente-int", password="x")
        cls.manager.groups.add(groups[MANAGER_GROUP])
        cls.operator = users.create_user("operador-int", password="x")
        cls.operator.groups.add(groups[OPERATOR_GROUP])
        cls.cliente = Conta.objects.create(nome="Maria Cliente", documento="123.456.789-09", email="m@example.com", telefone="(21) 99999-0000")
        proposta = Proposta.objects.create(conta=cls.cliente, valor_total=Decimal("1000"), status=Proposta.Status.RASCUNHO, data_validade=date(2026, 12, 31))
        cls.pedido = PedidoVenda.objects.create(proposta=proposta, valor_final=Decimal("1000"), data_faturamento=date(2026, 11, 1))


class TaxasCartaoTests(Base):
    def test_tabela_padrao_e_calculos(self):
        self.assertEqual(TaxaCartao.objects.count(), 10)
        dez = TaxaCartao.objects.get(parcelas=10)
        self.assertEqual(dez.percentual, Decimal("14.99"))
        self.assertEqual(dez.liquido(Decimal("100")), Decimal("85.01"))
        self.assertEqual(TaxaCartao.objects.get(parcelas=1).liquido(Decimal("100")), Decimal("96.01"))
        repasse = dez.valor_com_repasse(Decimal("100"))
        self.assertGreaterEqual(dez.liquido(repasse), Decimal("100"))
        self.client.force_login(self.manager)
        pagina = self.client.get(reverse("simulador-cartao") + "?valor=100,00")
        self.assertContains(pagina, "85,01")
        self.assertEqual(self.client.get(reverse("simulador-cartao") + "?valor=abc").status_code, 200)


@override_settings(CONFIG_ENCRYPTION_KEY=CHAVE)
class CobrancaTests(Base):
    def setUp(self):
        self.config = ConfiguracaoCobranca(ambiente=ConfiguracaoCobranca.Ambiente.SANDBOX)
        servico.salvar_chave(self.config, "$aact_chave_de_teste_1234567890")
        self.config.save()
        self.parcela = ContaReceber.objects.create(
            conta=self.cliente, pedido_venda=self.pedido, valor_parcela=Decimal("500"), data_vencimento=timezone.localdate() + timedelta(days=5)
        )
        self.chamadas = []

    def _falso(self, respostas):
        def urlopen(request, timeout):
            self.chamadas.append((request.get_method(), request.full_url, json.loads(request.data) if request.data else None, dict(request.header_items())))
            for trecho, dados in respostas:
                if trecho in request.full_url:
                    return Resposta(dados)
            raise AssertionError(f"URL inesperada: {request.full_url}")
        return urlopen

    def _emitir(self, forma="livre", **kw):
        respostas = [
            ("/customers?", {"data": []}),
            ("/customers", {"id": "cus_1"}),
            ("/identificationField", {"identificationField": "23790.00000 00000.000000 00000.000000 1 00000000050000"}),
            ("/pixQrCode", {"payload": "00020126pix", "encodedImage": "iVBORw0KGgo="}),
            ("/payments", {"id": "pay_1", "invoiceUrl": "https://sandbox.asaas.com/i/pay_1", "bankSlipUrl": "https://sandbox.asaas.com/b/pdf/pay_1"}),
        ]
        with mock.patch.object(servico, "urlopen", self._falso(respostas)):
            return servico.emitir(self.parcela, forma, usuario=self.manager, **kw)

    def test_emitir_boleto_pix_e_enviar(self):
        cobranca = self._emitir()
        self.assertEqual((cobranca.id_externo, cobranca.status), ("pay_1", "pendente"))
        self.assertTrue(cobranca.linha_digitavel.startswith("23790"))
        self.assertEqual(cobranca.pix_copia_cola, "00020126pix")
        criar = next(c for c in self.chamadas if c[0] == "POST" and c[1].endswith("/payments"))
        self.assertEqual(criar[2]["billingType"], "UNDEFINED")
        self.assertEqual(criar[2]["value"], 500.0)
        self.assertEqual(criar[2]["fine"], {"value": 2.0})
        self.assertEqual(criar[2]["externalReference"], cobranca.referencia)
        self.assertEqual(criar[3]["Access_token"], "$aact_chave_de_teste_1234567890")
        cliente = next(c for c in self.chamadas if c[0] == "POST" and c[1].endswith("/customers"))
        self.assertEqual(cliente[2]["cpfCnpj"], "12345678909")
        self.client.force_login(self.manager)
        pagina = self.client.get(reverse("cobranca-detalhe", args=[cobranca.pk]))
        self.assertContains(pagina, "Enviar pelo WhatsApp")
        self.assertContains(pagina, "wa.me/5521999990000")
        lista = self.client.get(reverse("record-list", args=["recebiveis"]))
        self.assertContains(lista, "Cobrança: aguardando pagamento")
        with self.assertRaises(servico.CobrancaErro):
            self._emitir()  # já existe cobrança aberta

    def test_cartao_parcelado_com_repasse(self):
        cobranca = self._emitir("cartao", parcelas=10, repassar_taxa=True)
        criar = next(c for c in self.chamadas if c[0] == "POST" and c[1].endswith("/payments"))
        self.assertEqual(criar[2]["installmentCount"], 10)
        self.assertEqual(Decimal(str(criar[2]["totalValue"])), cobranca.valor)
        self.assertGreater(cobranca.valor, Decimal("500"))
        self.assertTrue(cobranca.taxa_repassada)

    def test_webhook_da_baixa_tarifa_comissao_e_estorno(self):
        parceiro = Advogado.objects.create(nome="Luan", oab_numero="9", oab_uf="RJ", tipo="associado")
        ComissaoParceiro.objects.create(pedido_venda=self.pedido, parceiro=parceiro, percentual=Decimal("10"))
        cobranca = self._emitir()
        url = reverse("cobranca-webhook")
        evento = {"event": "PAYMENT_RECEIVED", "payment": {
            "id": "pay_1", "status": "RECEIVED", "value": 500, "netValue": 498.01, "billingType": "PIX",
            "paymentDate": "2026-11-29", "externalReference": cobranca.referencia,
        }}
        self.assertEqual(self.client.post(url, json.dumps(evento), content_type="application/json").status_code, 401)
        cabecalho = {"HTTP_ASAAS_ACCESS_TOKEN": self.config.webhook_token}
        for _ in range(2):  # reenvio do banco não duplica
            resposta = self.client.post(url, json.dumps(evento), content_type="application/json", **cabecalho)
            self.assertEqual(resposta.status_code, 200)
        cobranca.refresh_from_db()
        self.parcela.refresh_from_db()
        self.assertEqual((cobranca.status, cobranca.valor_liquido), ("paga", Decimal("498.01")))
        self.assertEqual(self.parcela.status_pagamento, "pago")
        self.assertEqual(self.parcela.pagamentos.count(), 1)
        self.assertEqual(ContaPagar.objects.get(categoria="tarifas").valor, Decimal("1.99"))
        self.assertEqual(ContaPagar.objects.get(categoria="parceiros").valor, Decimal("50.00"))

        estorno = {"event": "PAYMENT_REFUNDED", "payment": {**evento["payment"], "status": "REFUNDED"}}
        self.client.post(url, json.dumps(estorno), content_type="application/json", **cabecalho)
        cobranca.refresh_from_db()
        self.parcela.refresh_from_db()
        self.assertEqual(cobranca.status, "estornada")
        self.assertEqual(self.parcela.status_pagamento, "pendente")
        self.assertEqual(self.parcela.pagamentos.count(), 0)
        self.assertEqual(ContaPagar.objects.get(categoria="parceiros").status, "cancelado")

    def test_parcela_do_cartao_identificada_pela_referencia(self):
        cobranca = self._emitir("cartao", parcelas=3)
        evento = {"event": "PAYMENT_CONFIRMED", "payment": {
            "id": "pay_parcela_2", "status": "CONFIRMED", "value": 166.67, "billingType": "CREDIT_CARD",
            "externalReference": cobranca.referencia,
        }}
        servico.processar_evento(evento)
        cobranca.refresh_from_db()
        self.assertEqual((cobranca.status, cobranca.valor_pago), ("paga", cobranca.valor))

    def test_sem_configuracao_e_permissoes(self):
        ConfiguracaoCobranca.objects.all().delete()
        with self.assertRaises(servico.CobrancaErro):
            servico.emitir(self.parcela, "boleto")
        self.client.force_login(self.operator)
        self.assertEqual(self.client.get(reverse("cobranca-nova", args=[self.parcela.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("banco-configuracao")).status_code, 403)
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(reverse("cobranca-nova", args=[self.parcela.pk])), "não está configurada")

    def test_tela_de_configuracao(self):
        ConfiguracaoCobranca.objects.all().delete()
        self.client.force_login(self.admin)
        resposta = self.client.post(reverse("banco-configuracao"), {
            "provedor": "asaas", "ambiente": "sandbox", "api_key": "$aact_outra_chave_0987654321", "ativa": "on",
            "multa_percentual": "2", "juros_mensal": "1", "dias_vencimento_padrao": "3",
        })
        self.assertRedirects(resposta, reverse("banco-configuracao"), fetch_redirect_response=False)
        config = ConfiguracaoCobranca.objects.get()
        self.assertEqual(config.api_key_hint, "4321")
        self.assertTrue(config.webhook_token)
        pagina = self.client.get(reverse("banco-configuracao"))
        self.assertContains(pagina, config.webhook_token)
        self.assertNotContains(pagina, "$aact_outra_chave")
        invalido = self.client.post(reverse("banco-configuracao"), {
            "provedor": "asaas", "ambiente": "sandbox", "ativa": "on", "multa_percentual": "5", "juros_mensal": "1",
            "dias_vencimento_padrao": "3",
        })
        self.assertEqual(invalido.status_code, 200)


class DataJudTests(Base):
    def test_alias_pelo_numero(self):
        casos = {
            "0001234-56.2025.8.19.0001": "tjrj", "0001234-56.2025.8.07.0001": "tjdft", "0001234-56.2025.8.26.0100": "tjsp",
            "5009876-11.2026.4.02.5101": "trf2", "0001234-56.2025.5.01.0001": "trt1", "0001234-56.2025.5.00.0000": "tst",
            "0001234-56.2025.6.19.0001": "tre-rj", "0001234-56.2025.9.26.0001": "tjmsp", "123": None,
        }
        for numero, esperado in casos.items():
            self.assertEqual(datajud.alias_do_tribunal(numero), esperado, numero)

    def test_importa_movimentacoes_sem_duplicar(self):
        processo = Processo.objects.create(
            numero_cnj="5009876-11.2026.4.02.5101", titulo="Ação", cliente=self.cliente, tribunal="TRF2", responsavel=self.manager
        )
        enviados = []

        def falso(request, timeout):
            enviados.append((request.full_url, request.headers.get("Authorization")))
            return Resposta({"hits": {"hits": [{"_source": {
                "classe": {"nome": "Procedimento Comum"}, "orgaoJulgador": {"nome": "1ª Vara Federal"},
                "dataHoraUltimaAtualizacao": "2026-11-20T10:00:00",
                "movimentos": [
                    {"nome": "Distribuição", "dataHora": "2026-01-10T09:00:00"},
                    {"nome": "Conclusão", "dataHora": "2026-02-01T09:00:00", "complementosTabelados": [{"nome": "para despacho"}]},
                ],
            }}]}})

        with mock.patch.object(datajud, "urlopen", falso):
            r1 = datajud.sincronizar_processo(processo)
            r2 = datajud.sincronizar_processo(processo)
        self.assertEqual((r1["novas"], r2["novas"]), (2, 0))
        self.assertIn("api_publica_trf2", enviados[0][0])
        self.assertTrue(enviados[0][1].startswith("APIKey "))
        self.assertTrue(Movimentacao.objects.filter(descricao="Conclusão — para despacho", origem="datajud").exists())
        processo.refresh_from_db()
        self.assertEqual(processo.vara, "1ª Vara Federal")
        self.client.force_login(self.manager)
        with mock.patch.object(datajud, "urlopen", falso):
            resposta = self.client.post(reverse("processo-datajud", args=[processo.pk]))
        self.assertRedirects(resposta, reverse("processo-ai", args=[processo.pk]), fetch_redirect_response=False)


    @override_settings(CONFIG_ENCRYPTION_KEY=CHAVE)
    def test_usa_o_ponto_de_acesso_no_brasil(self):
        config = IntegracaoAPI(servico="djen", endereco="https://proxy.example.com/api/comunicacao")
        config.definir_chave("senha-proxy-1")
        config.save()
        enviados = []

        def falso(request, timeout):
            enviados.append(request)
            return Resposta({"hits": {"hits": []}})

        with mock.patch.object(datajud, "urlopen", falso):
            alias, registros = datajud.consultar("0001234-56.2025.8.19.0001")
        self.assertEqual((alias, registros), ("tjrj", []))
        self.assertEqual(enviados[0].full_url, "https://proxy.example.com/api/datajud")
        self.assertEqual(enviados[0].headers["X-proxy-token"], "senha-proxy-1")
        self.assertEqual(json.loads(enviados[0].data), {"alias": "tjrj", "numeroProcesso": "00012345620258190001"})


@override_settings(CONFIG_ENCRYPTION_KEY=CHAVE)
class AssinaturaTests(Base):
    def _certificado(self):
        from core.models import A1Certificate
        from core.secure_storage import encrypt_bytes, encrypt_text

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "BENITES SILVA ADVOCACIA:12345678000199")])
        agora = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(key.public_key())
                .serial_number(7).not_valid_before(agora - timedelta(days=1)).not_valid_after(agora + timedelta(days=30))
                .sign(key, hashes.SHA256()))
        pfx = pkcs12.serialize_key_and_certificates(b"a1", key, cert, None, serialization.BestAvailableEncryption(b"senha"))
        A1Certificate.objects.create(
            encrypted_file=encrypt_bytes(pfx), encrypted_password=encrypt_text("senha"), original_filename="a1.pfx",
            serial_number="7", valid_until=agora + timedelta(days=30),
        )

    def test_assinatura_icp_com_certificado_do_escritorio(self):
        self._certificado()
        assinado, titular = assinar_pdf(pdf_simples())
        self.assertTrue(assinado.startswith(b"%PDF"))
        self.assertIn(b"/ByteRange", assinado)
        self.assertEqual(titular, "BENITES SILVA ADVOCACIA:12345678000199")
        documento = DocumentoAssinatura.objects.create(titulo="Procuração", nome_arquivo="p.pdf", arquivo=pdf_simples())
        self.client.force_login(self.operator)
        self.assertEqual(self.client.post(reverse("assinatura-detalhe", args=[documento.pk]), {"acao": "icp"}).status_code, 403)
        self.client.force_login(self.admin)
        self.client.post(reverse("assinatura-detalhe", args=[documento.pk]), {"acao": "icp"})
        documento.refresh_from_db()
        self.assertTrue(documento.icp_em)
        baixado = self.client.get(reverse("assinatura-baixar", args=[documento.pk, "assinado"]))
        self.assertIn(b"/ByteRange", baixado.content)

    def test_documento_a_partir_do_modelo_e_envio_ao_autentique(self):
        from juridico.models import ModeloDocumento

        IntegracaoAPI.objects.create(servico="autentique")
        config = IntegracaoAPI.objects.get()
        config.definir_chave("token-autentique-123456")
        config.save()
        modelo = ModeloDocumento.objects.filter(ativo=True).first()
        self.client.force_login(self.manager)
        resposta = self.client.get(reverse("assinatura-nova") + f"?conta={self.cliente.pk}&modelo={modelo.pk}")
        documento = DocumentoAssinatura.objects.get()
        self.assertRedirects(resposta, reverse("assinatura-detalhe", args=[documento.pk]), fetch_redirect_response=False)
        self.assertEqual(documento.conta, self.cliente)
        self.assertContains(self.client.get(reverse("assinatura-detalhe", args=[documento.pk])), "m@example.com")

        enviados = []

        def falso(request, timeout):
            enviados.append(request)
            if b"createDocument" in request.data:
                return Resposta({"data": {"createDocument": {"id": "a" * 64, "signatures": [
                    {"public_id": "s1", "name": "Maria Cliente", "email": "m@example.com", "action": {"name": "SIGN"},
                     "link": {"short_link": "https://assina.ae/x"}}]}}})
            return Resposta({"data": {"document": {"id": "a" * 64, "files": {"signed": "https://autentique/x.pdf"}, "signatures": [
                {"public_id": "s1", "name": "Maria Cliente", "email": "m@example.com", "action": {"name": "SIGN"},
                 "signed": {"created_at": "2026-11-29 10:00:00"}}]}}})

        with mock.patch.object(autentique, "urlopen", falso):
            self.client.post(reverse("assinatura-detalhe", args=[documento.pk]), {
                "acao": "enviar", "nome": ["Maria Cliente"], "via": ["email"], "email": ["m@example.com"], "telefone": [""],
            })
        documento.refresh_from_db()
        self.assertEqual((documento.status, documento.id_autentique), ("enviado", "a" * 64))
        self.assertIn(b"multipart/form-data", enviados[0].headers["Content-type"].encode())
        self.assertEqual(enviados[0].headers["Authorization"], "Bearer token-autentique-123456")
        self.assertIn(b"%PDF", enviados[0].data)

        def falso_baixa(request, timeout):
            if request.full_url.endswith(".pdf"):
                return Resposta(None, bruto=b"%PDF-assinado")
            return falso(request, timeout)

        with mock.patch.object(autentique, "urlopen", falso_baixa):
            webhook = reverse("assinatura-webhook", args=[config.webhook_token])
            self.assertEqual(self.client.post(reverse("assinatura-webhook", args=["errado"]), "{}", content_type="application/json").status_code, 401)
            self.client.post(webhook, json.dumps({"event": {"data": {"id": "a" * 64}}}), content_type="application/json")
        documento.refresh_from_db()
        self.assertEqual(documento.status, "assinado")
        self.assertEqual(bytes(documento.arquivo_assinado), b"%PDF-assinado")

    def test_sem_autentique_mostra_aviso(self):
        documento = DocumentoAssinatura.objects.create(titulo="X", nome_arquivo="x.pdf", arquivo=pdf_simples())
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(reverse("assinatura-detalhe", args=[documento.pk])), "não está conectado")
        with self.assertRaises(autentique.AutentiqueErro):
            autentique.enviar_documento(documento, [{"nome": "A", "email": "a@a.com"}])


@override_settings(CONFIG_ENCRYPTION_KEY=CHAVE)
class IntegracoesTests(Base):
    def test_pagina_e_formularios(self):
        self.client.force_login(self.operator)
        self.assertEqual(self.client.get(reverse("integracoes")).status_code, 403)
        self.client.force_login(self.admin)
        pagina = self.client.get(reverse("integracoes"))
        for nome in ("Banco e cobranças", "Autentique", "Certificado digital A1", "DataJud", "DJEN", "WhatsApp", "E-mail", "IA"):
            self.assertContains(pagina, nome)
        self.client.post(reverse("integracao-api", args=["djen"]), {"endereco": "https://proxy.example.com/api/comunicacao", "chave": "senha-proxy-1", "ativa": "on"})
        from juridico.djen import configuracao_proxy

        self.assertEqual(configuracao_proxy(), ("https://proxy.example.com/api/comunicacao", "senha-proxy-1"))
        self.assertEqual(self.client.post(reverse("integracao-api", args=["autentique"]), {"ativa": "on"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("integracao-api", args=["inexistente"])).status_code, 404)
        self.assertContains(self.client.get(reverse("integracao-api", args=["datajud"])), "chave pública")


class JurisprudenciaTests(Base):
    def test_links_de_todos_os_tribunais(self):
        self.client.force_login(self.manager)
        pagina = self.client.get(reverse("jurisprudencia") + "?q=dano+moral+voo")
        for sigla in ("STF", "STJ", "TJRJ", "TJDFT", "TJSP", "TRF6", "TRT24", "JusBrasil"):
            self.assertContains(pagina, sigla)
        self.assertContains(pagina, "site%3Atjrj.jus.br")
        self.assertContains(self.client.get(reverse("jurisprudencia")), "Digite os termos")
