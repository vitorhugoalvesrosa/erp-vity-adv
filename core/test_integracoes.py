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


class FalsoBanco:
    """Substitui o urlopen dos bancos: responde conforme trechos da URL e guarda as chamadas."""

    def __init__(self, respostas):
        self.respostas = respostas
        self.chamadas = []

    def __call__(self, request, timeout, context=None):
        corpo = request.data
        try:
            corpo = json.loads(corpo) if corpo else None
        except ValueError:
            corpo = corpo.decode()
        self.chamadas.append({"metodo": request.get_method(), "url": request.full_url, "corpo": corpo,
                              "headers": dict(request.header_items()), "mtls": context is not None})
        for metodo, trecho, dados in self.respostas:
            if (metodo is None or metodo == request.get_method()) and trecho in request.full_url:
                return Resposta(dados)
        raise AssertionError(f"URL inesperada: {request.get_method()} {request.full_url}")

    def chamada(self, metodo, trecho):
        return next(c for c in self.chamadas if c["metodo"] == metodo and trecho in c["url"])


def conta_banco(provedor, **extra):
    config = ConfiguracaoCobranca(provedor=provedor, ambiente="sandbox", nome=provedor, **extra)
    if provedor in ("asaas", "mercadopago"):
        servico.salvar_chave(config, "chave-de-teste-123456789012345")
    else:
        config.client_id = "client-id"
        servico.salvar_segredos(config, client_secret="segredo-123")
    config.save()
    return config


def certificado_pem():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "app-inter")])
    agora = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(key.public_key()).serial_number(3)
            .not_valid_before(agora - timedelta(days=1)).not_valid_after(agora + timedelta(days=365)).sign(key, hashes.SHA256()))
    return (cert.public_bytes(serialization.Encoding.PEM),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


@override_settings(CONFIG_ENCRYPTION_KEY=CHAVE)
class CobrancaBase(Base):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.parcela = ContaReceber.objects.create(
            conta=self.cliente, pedido_venda=self.pedido, valor_parcela=Decimal("500"), data_vencimento=timezone.localdate() + timedelta(days=5)
        )

    def emitir(self, config, respostas, forma="livre", **kw):
        falso = FalsoBanco(respostas)
        with mock.patch("financeiro.bancos.base.urlopen", falso):
            cobranca = servico.emitir(self.parcela, forma, usuario=self.manager, config_id=config.pk, webhook_url="https://erp/wh", **kw)
        return cobranca, falso

    def webhook(self, config, corpo, respostas=(), content_type="application/json", token=None):
        url = reverse("cobranca-webhook", args=[config.pk, token or config.webhook_token])
        falso = FalsoBanco(list(respostas))
        with mock.patch("financeiro.bancos.base.urlopen", falso):
            if content_type == "form":
                resposta = self.client.post(url, corpo)
            else:
                resposta = self.client.post(url, json.dumps(corpo), content_type=content_type)
        return resposta, falso


ASAAS_EMISSAO = [
    ("GET", "/customers?", {"data": []}),
    ("POST", "/customers", {"id": "cus_1"}),
    ("GET", "/identificationField", {"identificationField": "23790.00000 00000.000000 00000.000000 1 00000000050000"}),
    ("GET", "/pixQrCode", {"payload": "00020126pix", "encodedImage": "iVBORw0KGgo="}),
    ("POST", "/payments", {"id": "pay_1", "invoiceUrl": "https://sandbox.asaas.com/i/pay_1", "bankSlipUrl": "https://sandbox.asaas.com/b/pdf/pay_1"}),
]


class AsaasTests(CobrancaBase):
    def setUp(self):
        super().setUp()
        self.config = conta_banco("asaas")

    def test_emitir_e_enviar(self):
        cobranca, falso = self.emitir(self.config, ASAAS_EMISSAO)
        self.assertEqual((cobranca.id_externo, cobranca.status, cobranca.configuracao), ("pay_1", "pendente", self.config))
        self.assertTrue(cobranca.linha_digitavel.startswith("23790"))
        criar = falso.chamada("POST", "/payments")
        self.assertEqual((criar["corpo"]["billingType"], criar["corpo"]["value"], criar["corpo"]["fine"]), ("UNDEFINED", 500.0, {"value": 2.0}))
        self.assertEqual(criar["headers"]["Access_token"], "chave-de-teste-123456789012345")
        self.assertEqual(falso.chamada("POST", "/customers")["corpo"]["cpfCnpj"], "12345678909")
        self.client.force_login(self.manager)
        pagina = self.client.get(reverse("cobranca-detalhe", args=[cobranca.pk]))
        self.assertContains(pagina, "wa.me/5521999990000")
        self.assertContains(self.client.get(reverse("record-list", args=["recebiveis"])), "Cobrança: aguardando pagamento")
        with self.assertRaises(servico.CobrancaErro):
            self.emitir(self.config, ASAAS_EMISSAO)  # já existe cobrança aberta

    def test_cartao_parcelado_com_repasse(self):
        cobranca, falso = self.emitir(self.config, ASAAS_EMISSAO, "cartao", parcelas=10, repassar_taxa=True)
        criar = falso.chamada("POST", "/payments")
        self.assertEqual(criar["corpo"]["installmentCount"], 10)
        self.assertEqual(Decimal(str(criar["corpo"]["totalValue"])), cobranca.valor)
        self.assertGreater(cobranca.valor, Decimal("500"))

    def test_webhook_baixa_tarifa_comissao_e_estorno(self):
        parceiro = Advogado.objects.create(nome="Luan", oab_numero="9", oab_uf="RJ", tipo="associado")
        ComissaoParceiro.objects.create(pedido_venda=self.pedido, parceiro=parceiro, percentual=Decimal("10"))
        cobranca, _ = self.emitir(self.config, ASAAS_EMISSAO)
        evento = {"event": "PAYMENT_RECEIVED", "payment": {
            "id": "pay_1", "status": "RECEIVED", "value": 500, "netValue": 498.01, "billingType": "PIX",
            "paymentDate": "2026-11-29", "externalReference": cobranca.referencia,
        }}
        self.assertEqual(self.webhook(self.config, evento, token="errado")[0].status_code, 401)
        for _ in range(2):  # reenvio não duplica
            self.assertEqual(self.webhook(self.config, evento)[0].status_code, 200)
        cobranca.refresh_from_db()
        self.parcela.refresh_from_db()
        self.assertEqual((cobranca.status, cobranca.valor_liquido, self.parcela.status_pagamento), ("paga", Decimal("498.01"), "pago"))
        self.assertEqual(self.parcela.pagamentos.count(), 1)
        self.assertEqual(ContaPagar.objects.get(categoria="tarifas").valor, Decimal("1.99"))
        self.assertEqual(ContaPagar.objects.get(categoria="parceiros").valor, Decimal("50.00"))
        self.webhook(self.config, {"event": "PAYMENT_REFUNDED", "payment": {**evento["payment"], "status": "REFUNDED"}})
        cobranca.refresh_from_db()
        self.parcela.refresh_from_db()
        self.assertEqual((cobranca.status, self.parcela.status_pagamento, self.parcela.pagamentos.count()), ("estornada", "pendente", 0))
        self.assertEqual(ContaPagar.objects.get(categoria="parceiros").status, "cancelado")

    def test_parcela_do_cartao_pela_referencia(self):
        cobranca, _ = self.emitir(self.config, ASAAS_EMISSAO, "cartao", parcelas=3)
        self.webhook(self.config, {"event": "PAYMENT_CONFIRMED", "payment": {
            "id": "pay_parcela_2", "status": "CONFIRMED", "value": 166.67, "billingType": "CREDIT_CARD",
            "externalReference": cobranca.referencia,
        }})
        cobranca.refresh_from_db()
        self.assertEqual((cobranca.status, cobranca.valor_pago), ("paga", cobranca.valor))


class InterTests(CobrancaBase):
    def setUp(self):
        super().setUp()
        cert, chave = certificado_pem()
        self.config = ConfiguracaoCobranca(provedor="inter", ambiente="sandbox", client_id="cid")
        servico.salvar_segredos(self.config, client_secret="sec", certificado=cert, chave_privada=chave)
        self.config.save()
        self.respostas = [
            ("POST", "/oauth/v2/token", {"access_token": "tok", "expires_in": 3600}),
            ("POST", "/cobranca/v3/cobrancas", {"codigoSolicitacao": "uuid-1"}),
            ("GET", "/cobranca/v3/cobrancas/uuid-1", {"cobranca": {"situacao": "A_RECEBER"}, "boleto": {"linhaDigitavel": "07790001"}, "pix": {"pixCopiaECola": "000201inter"}}),
        ]

    def test_exige_endereco_e_emite_com_mtls(self):
        with self.assertRaisesMessage(servico.CobrancaErro, "endereço"):
            self.emitir(self.config, self.respostas, "boleto")
        Conta.objects.filter(pk=self.cliente.pk).update(endereco="Rua A, 10", bairro="Centro", cidade="Rio de Janeiro", uf="RJ", cep="20000-000")
        self.parcela.cobrancas.all().delete()
        self.parcela.refresh_from_db()
        cobranca, falso = self.emitir(self.config, self.respostas, "boleto")
        self.assertEqual((cobranca.id_externo, cobranca.linha_digitavel, cobranca.pix_copia_cola), ("uuid-1", "07790001", "000201inter"))
        self.assertTrue(all(c["mtls"] for c in falso.chamadas))
        criar = falso.chamada("POST", "/cobranca/v3/cobrancas")
        self.assertEqual(criar["corpo"]["pagador"]["tipoPessoa"], "FISICA")
        self.assertEqual(criar["corpo"]["multa"], {"codigo": "PERCENTUAL", "taxa": 2.0})
        self.assertEqual(criar["headers"]["Authorization"], "Bearer tok")
        with self.assertRaises(servico.CobrancaErro):
            self.emitir(self.config, self.respostas, "cartao")  # o Inter não faz cartão

        resposta, falso = self.webhook(self.config, [{"codigoSolicitacao": "uuid-1", "situacao": "RECEBIDO"}], [
            ("POST", "/oauth/v2/token", {"access_token": "tok"}),
            ("GET", "/cobranca/v3/cobrancas/uuid-1", {"cobranca": {"situacao": "RECEBIDO", "valorTotalRecebido": "500.00",
                                                                  "dataSituacao": "2026-11-28", "origemRecebimento": "PIX"}}),
        ])
        self.assertEqual(resposta.status_code, 200)
        cobranca.refresh_from_db()
        self.assertEqual((cobranca.status, cobranca.pago_em), ("paga", date(2026, 11, 28)))
        self.assertEqual(cobranca.pagamento.metodo_pagamento, "pix")


class MercadoPagoTests(CobrancaBase):
    def setUp(self):
        super().setUp()
        self.config = conta_banco("mercadopago")

    def test_pix_link_cartao_e_webhook(self):
        cobranca, falso = self.emitir(self.config, [("POST", "/v1/payments", {
            "id": 123, "point_of_interaction": {"transaction_data": {"qr_code": "000201mp", "qr_code_base64": "iVBOR", "ticket_url": "https://mp/t/123"}},
        })], "pix")
        self.assertEqual((cobranca.id_externo, cobranca.pix_copia_cola), ("123", "000201mp"))
        corpo = falso.chamada("POST", "/v1/payments")
        self.assertEqual((corpo["corpo"]["payment_method_id"], corpo["corpo"]["notification_url"]), ("pix", "https://erp/wh"))
        self.assertIn("X-idempotency-key", corpo["headers"])

        resposta, _ = self.webhook(self.config, {"type": "payment", "data": {"id": "123"}}, [("GET", "/v1/payments/123", {
            "id": 123, "status": "approved", "transaction_amount": 500, "date_approved": "2026-11-29T10:00:00.000-03:00",
            "payment_type_id": "bank_transfer", "external_reference": cobranca.referencia,
            "transaction_details": {"net_received_amount": 495.05},
        })])
        cobranca.refresh_from_db()
        self.assertEqual((cobranca.status, cobranca.valor_liquido), ("paga", Decimal("495.05")))

    def test_cartao_gera_link_de_pagamento(self):
        cobranca, falso = self.emitir(self.config, [("POST", "/checkout/preferences", {
            "id": "pref-9", "init_point": "https://mp/prod", "sandbox_init_point": "https://mp/sandbox",
        })], "cartao", parcelas=6)
        self.assertEqual((cobranca.id_externo, cobranca.link_pagamento), ("pref:pref-9", "https://mp/sandbox"))
        self.assertEqual(falso.chamada("POST", "/checkout/preferences")["corpo"]["payment_methods"]["installments"], 6)
        with mock.patch("financeiro.bancos.base.urlopen", FalsoBanco([("GET", "/v1/payments/search", {"results": [
            {"id": 77, "status": "approved", "transaction_amount": 520, "payment_type_id": "credit_card", "date_approved": "2026-11-29"}]})])):
            servico.atualizar(cobranca)
        cobranca.refresh_from_db()
        self.assertEqual((cobranca.status, cobranca.pagamento.metodo_pagamento), ("paga", "cartao"))


class EfiTests(CobrancaBase):
    def setUp(self):
        super().setUp()
        self.config = conta_banco("efi")

    def test_bolix_e_notificacao(self):
        cobranca, falso = self.emitir(self.config, [
            ("POST", "/v1/authorize", {"access_token": "efi-tok", "expires_in": 600}),
            ("POST", "/v1/charge/one-step", {"data": {"charge_id": 555, "barcode": "36490001", "link": "https://efi/l/555",
                                                      "billet_link": "https://efi/b/555", "pix": {"qrcode": "000201efi", "qrcode_image": "data:image/png;base64,QUJD"}}}),
        ], "boleto")
        self.assertEqual((cobranca.id_externo, cobranca.linha_digitavel, cobranca.pix_qrcode), ("555", "36490001", "QUJD"))
        auth = falso.chamada("POST", "/v1/authorize")
        self.assertTrue(auth["headers"]["Authorization"].startswith("Basic "))
        boleto = falso.chamada("POST", "/v1/charge/one-step")["corpo"]
        self.assertEqual(boleto["items"][0]["value"], 50000)
        self.assertEqual(boleto["payment"]["banking_billet"]["configurations"], {"fine": 200, "interest": 33})

        resposta, _ = self.webhook(self.config, {"notification": "tok-notif"}, [
            ("POST", "/v1/authorize", {"access_token": "efi-tok"}),
            ("GET", "/v1/notification/tok-notif", {"data": [{"identifiers": {"charge_id": 555}, "custom_id": cobranca.referencia, "status": {"current": "paid"}}]}),
            ("GET", "/v1/charge/555", {"data": {"status": "paid", "total": 50000, "history": [{"message": "Pagamento confirmado", "created_at": "2026-11-29 09:00:00"}]}}),
        ], content_type="form")
        self.assertEqual(resposta.status_code, 200)
        cobranca.refresh_from_db()
        self.assertEqual((cobranca.status, cobranca.valor_pago, cobranca.pago_em), ("paga", Decimal("500"), date(2026, 11, 29)))


@override_settings(CONFIG_ENCRYPTION_KEY=CHAVE)
class ContasBancariasTests(CobrancaBase):
    def test_varias_contas_padrao_e_escolha(self):
        asaas = conta_banco("asaas", padrao=True)
        efi = conta_banco("efi")
        self.assertEqual(servico.configuracao(), asaas)
        efi.padrao = True
        efi.save()
        asaas.refresh_from_db()
        self.assertFalse(asaas.padrao)
        self.client.force_login(self.manager)
        pagina = self.client.get(reverse("cobranca-nova", args=[self.parcela.pk]))
        self.assertContains(pagina, "capacidades-bancos")
        self.assertContains(pagina, "efi (testes)")

    def test_telas_de_configuracao_por_banco(self):
        self.client.force_login(self.admin)
        lista = self.client.get(reverse("banco-configuracao"))
        for nome in ("Asaas", "Banco Inter", "Mercado Pago", "Efí", "extrato OFX"):
            self.assertContains(lista, nome)
        resposta = self.client.post(reverse("banco-conta-nova", args=["asaas"]), {
            "nome": "Asaas principal", "ambiente": "sandbox", "api_key": "$aact_outra_chave_0987654321", "ativa": "on",
            "multa_percentual": "2", "juros_mensal": "1", "dias_vencimento_padrao": "3",
        })
        config = ConfiguracaoCobranca.objects.get()
        self.assertRedirects(resposta, reverse("banco-conta", args=[config.pk]), fetch_redirect_response=False)
        self.assertTrue(config.padrao)  # primeira conta
        pagina = self.client.get(reverse("banco-conta", args=[config.pk]))
        self.assertContains(pagina, config.webhook_token)
        self.assertNotContains(pagina, "$aact_outra_chave")
        cert, chave = certificado_pem()
        from django.core.files.uploadedfile import SimpleUploadedFile

        resposta = self.client.post(reverse("banco-conta-nova", args=["inter"]), {
            "nome": "Inter", "ambiente": "producao", "client_id": "cid", "client_secret": "sec", "ativa": "on",
            "multa_percentual": "2", "juros_mensal": "1", "dias_vencimento_padrao": "3",
            "certificado": SimpleUploadedFile("app.crt", cert), "chave_privada": SimpleUploadedFile("app.key", chave),
        })
        inter = ConfiguracaoCobranca.objects.get(provedor="inter")
        self.assertTrue(inter.tem_chave)
        self.assertIn("válido até", inter.certificado_info)
        invalido = self.client.post(reverse("banco-conta-nova", args=["inter"]), {
            "ambiente": "producao", "client_id": "cid", "client_secret": "sec", "multa_percentual": "2", "juros_mensal": "1",
            "dias_vencimento_padrao": "3", "certificado": SimpleUploadedFile("x.crt", b"lixo"),
        })
        self.assertEqual(invalido.status_code, 200)
        self.assertEqual(self.client.get(reverse("banco-conta-nova", args=["banco-fake"])).status_code, 404)

    def test_sem_conta_e_permissoes(self):
        with self.assertRaises(servico.CobrancaErro):
            servico.emitir(self.parcela, "boleto")
        self.client.force_login(self.operator)
        self.assertEqual(self.client.get(reverse("cobranca-nova", args=[self.parcela.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("banco-configuracao")).status_code, 403)
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(reverse("cobranca-nova", args=[self.parcela.pk])), "Nenhuma conta bancária")


OFX = """OFXHEADER:100
DATA:OFXSGML
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKACCTFROM><BANKID>341<BRANCHID>1234<ACCTID>56789-0</BANKACCTFROM>
<BANKTRANLIST>
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261128100000[-3:BRT]<TRNAMT>500.00<FITID>A1<MEMO>PIX RECEBIDO MARIA CLIENTE</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261128<TRNAMT>-80.00<FITID>A2<MEMO>TARIFA</STMTTRN>
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261127<TRNAMT>1234.56<FITID>A3<MEMO>TED JOSE</STMTTRN>
</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""


class ConciliacaoTests(CobrancaBase):
    def test_ofx_sugere_e_baixa_uma_vez(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from financeiro.conciliacao import ler_ofx

        banco, creditos = ler_ofx(OFX.encode("cp1252"))
        self.assertEqual(banco, "341-1234-56789-0")
        self.assertEqual([(c.fitid, c.valor) for c in creditos], [("A1", Decimal("500.00")), ("A3", Decimal("1234.56"))])
        self.client.force_login(self.manager)
        self.client.post(reverse("conciliacao"), {"ofx": SimpleUploadedFile("extrato.ofx", OFX.encode())})
        pagina = self.client.get(reverse("conciliacao"))
        self.assertContains(pagina, "Maria Cliente — vence")
        self.assertContains(pagina, "Nenhuma parcela em aberto com este valor")
        self.client.post(reverse("conciliacao"), {"acao": "confirmar", "parcela_0": str(self.parcela.pk), "parcela_1": "ignorar"})
        self.parcela.refresh_from_db()
        self.assertEqual(self.parcela.status_pagamento, "pago")
        self.assertEqual(self.parcela.pagamentos.get().metodo_pagamento, "pix")
        self.client.post(reverse("conciliacao"), {"acao": "confirmar", "parcela_0": str(self.parcela.pk)})
        self.assertEqual(self.parcela.pagamentos.count(), 1)
        self.assertContains(self.client.get(reverse("conciliacao")), "Já conciliado")
        self.assertContains(self.client.post(reverse("conciliacao"), {"ofx": SimpleUploadedFile("x.txt", b"oi")}, follow=True), "não parece um extrato OFX")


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
