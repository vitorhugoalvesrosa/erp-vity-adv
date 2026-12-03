from io import BytesIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from core.access_control import MANAGER_GROUP, OPERATOR_GROUP, setup_access_groups
from crm import importacao
from crm.models import Conta


def planilha(linhas, cabecalho=None):
    livro = Workbook()
    aba = livro.active
    aba.title = "Clientes"
    aba.append(cabecalho or [c[1] + (" *" if c[3] else "") for c in importacao.COLUNAS])
    for linha in linhas:
        aba.append(linha)
    saida = BytesIO()
    livro.save(saida)
    return SimpleUploadedFile("clientes.xlsx", saida.getvalue())


def linha(**campos):
    return [campos.get(c[0], "") for c in importacao.COLUNAS]


class ImportacaoRegrasTests(TestCase):
    def test_modelo_tem_cabecalho_e_instrucoes(self):
        livro = load_workbook(BytesIO(importacao.gerar_modelo()))
        self.assertEqual(livro.sheetnames, ["Clientes", "Instruções"])
        cabecalho = [c.value for c in livro["Clientes"][1]]
        self.assertEqual(cabecalho[0], "Nome / razão social *")
        self.assertEqual(cabecalho[1], "CPF / CNPJ *")
        # Sem exemplos na aba Clientes, para não serem importados por engano.
        valores = [c.value for linha in livro["Clientes"].iter_rows(min_row=2) for c in linha if c.value not in (None, "")]
        self.assertEqual(valores, [])

    def test_modelo_vazio_e_recusado(self):
        arquivo = SimpleUploadedFile("modelo.xlsx", importacao.gerar_modelo())
        with self.assertRaisesMessage(importacao.PlanilhaInvalida, "não tem clientes"):
            importacao.ler_planilha(arquivo, arquivo.name)

    def test_le_cabecalho_com_outros_nomes_e_csv(self):
        csv = "Cliente;CPF;Celular;Cidade\nAna Souza;529.982.247-25;(11) 98888-7777;Santos\n".encode("utf-8-sig")
        registros = importacao.ler_planilha(BytesIO(csv), "base.csv")
        self.assertEqual(registros, [(2, {"nome": "Ana Souza", "documento": "529.982.247-25", "telefone": "(11) 98888-7777", "cidade": "Santos"})])

    def test_sem_cabecalho(self):
        with self.assertRaisesMessage(importacao.PlanilhaInvalida, "cabeçalho"):
            importacao.ler_planilha(planilha([["x"]], cabecalho=["Qualquer", "Coisa"]), "a.xlsx")

    def test_documento_numerico_do_excel(self):
        registros = importacao.ler_planilha(planilha([linha(nome="Ana", documento=52998224725.0)]), "a.xlsx")
        self.assertEqual(registros[0][1]["documento"], "52998224725")

    def test_validacoes(self):
        Conta.objects.create(nome="Já Existe", documento="111.444.777-35")
        registros = [
            (2, {"nome": "Ana", "documento": "52998224725", "email": "ANA@EXEMPLO.COM", "cep": "01310100", "status": "Negociação"}),
            (3, {"nome": "", "documento": "123"}),
            (4, {"nome": "Empresa", "documento": "11222333000181", "tipo_pessoa": "PF"}),
            (5, {"nome": "Ana de novo", "documento": "529.982.247-25"}),
            (6, {"nome": "Duplicado no banco", "documento": "11144477735"}),
            (7, {"nome": "Bia", "documento": "12345678900", "email": "sem-arroba", "uf": "XX", "status": "VIP"}),
        ]
        itens = {i["linha"]: i for i in importacao.analisar(registros)}
        self.assertEqual(itens[2]["acao"], "novo")
        self.assertEqual(itens[2]["dados"]["documento"], "529.982.247-25")
        self.assertEqual(itens[2]["dados"]["tipo_pessoa"], "pf")
        self.assertEqual(itens[2]["dados"]["email"], "ana@exemplo.com")
        self.assertEqual(itens[2]["dados"]["cep"], "01310-100")
        self.assertEqual(itens[2]["dados"]["status"], "negociacao")
        self.assertEqual(itens[3]["acao"], "erro")
        self.assertEqual(len(itens[3]["erros"]), 2)
        self.assertIn("CNPJ", itens[4]["erros"][0])
        self.assertIn("repetido na planilha", itens[5]["erros"][0])
        self.assertEqual(itens[6]["acao"], "ignorar")
        self.assertEqual(itens[7]["acao"], "erro")
        self.assertEqual(len(itens[7]["erros"]), 3)
        self.assertTrue(any("dígito verificador" in a for a in itens[7]["avisos"]))
        self.assertEqual(importacao.resumo(itens.values())["erro"], 4)

    def test_completa_endereco_pelo_cep(self):
        consulta = mock.Mock(return_value={"logradouro": "Avenida Paulista", "bairro": "Bela Vista", "cidade": "São Paulo", "uf": "SP"})
        itens = importacao.analisar(
            [(2, {"nome": "Ana", "documento": "52998224725", "cep": "01310-100", "endereco": "Av. Paulista, 1000"})],
            completar_cep=True, consultar_cep=consulta,
        )
        dados = itens[0]["dados"]
        self.assertEqual(dados["endereco"], "Av. Paulista, 1000")  # o que veio preenchido é mantido
        self.assertEqual((dados["bairro"], dados["cidade"], dados["uf"]), ("Bela Vista", "São Paulo", "SP"))
        consulta.assert_called_once_with("01310100")

    def test_cep_fora_do_ar_nao_impede(self):
        consulta = mock.Mock(side_effect=RuntimeError("fora"))
        itens = importacao.analisar([(2, {"nome": "Ana", "documento": "52998224725", "cep": "01310100"})], completar_cep=True, consultar_cep=consulta)
        self.assertEqual(itens[0]["acao"], "novo")
        self.assertIn("indisponível", itens[0]["avisos"][0])

    def test_importar_cria_e_atualiza_so_o_preenchido(self):
        existente = Conta.objects.create(nome="Ana", documento="52998224725", email="antigo@x.com", telefone="1111", status="cliente")
        itens = importacao.analisar(
            [
                (2, {"nome": "Ana Souza", "documento": "529.982.247-25", "telefone": "2222"}),
                (3, {"nome": "Bruno", "documento": "11222333000181"}),
            ],
            atualizar_existentes=True,
        )
        self.assertEqual([i["acao"] for i in itens], ["atualizar", "novo"])
        self.assertEqual(importacao.importar(itens), {"criados": 1, "atualizados": 1, "ignorados": 0})
        existente.refresh_from_db()
        self.assertEqual((existente.nome, existente.telefone, existente.email, existente.status), ("Ana Souza", "2222", "antigo@x.com", "cliente"))
        bruno = Conta.objects.get(nome="Bruno")
        self.assertEqual((bruno.documento, bruno.tipo_pessoa, bruno.status), ("11.222.333/0001-81", "pj", "lead"))

    def test_importar_nao_duplica_cadastro_feito_depois_da_conferencia(self):
        itens = importacao.analisar([(2, {"nome": "Ana", "documento": "52998224725"})])
        Conta.objects.create(nome="Ana (cadastrada antes)", documento="529.982.247-25")
        self.assertEqual(importacao.importar(itens)["ignorados"], 1)
        self.assertEqual(Conta.objects.count(), 1)


class ImportacaoTelaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        users = get_user_model().objects
        cls.gerente = users.create_user("imp-gerente", password="test-password")
        cls.gerente.groups.add(groups[MANAGER_GROUP])
        cls.operador = users.create_user("imp-operador", password="test-password")
        cls.operador.groups.add(groups[OPERATOR_GROUP])

    def test_operador_sem_permissao(self):
        self.client.force_login(self.operador)
        self.assertEqual(self.client.get(reverse("clientes-importar")).status_code, 403)
        self.assertEqual(self.client.get(reverse("clientes-modelo")).status_code, 403)

    def test_baixa_modelo(self):
        self.client.force_login(self.gerente)
        resposta = self.client.get(reverse("clientes-modelo"))
        self.assertEqual(resposta.status_code, 200)
        self.assertIn("modelo-importacao-clientes.xlsx", resposta["Content-Disposition"])

    def test_lista_de_clientes_mostra_botao(self):
        self.client.force_login(self.gerente)
        self.assertContains(self.client.get(reverse("record-list", args=["contas"])), reverse("clientes-importar"))

    def test_fluxo_conferir_e_confirmar(self):
        self.client.force_login(self.gerente)
        url = reverse("clientes-importar")
        arquivo = planilha([linha(nome="Ana Souza", documento="529.982.247-25"), linha(nome="", documento="1")])
        self.client.post(url, {"acao": "enviar", "arquivo": arquivo})
        self.assertEqual(Conta.objects.count(), 0)  # nada gravado antes de confirmar

        tela = self.client.get(url)
        self.assertContains(tela, "Ana Souza")
        self.assertContains(tela, "Nome em branco.")
        self.assertContains(tela, "Importar 1 cliente")
        self.assertNotContains(self.client.get(url, {"ver": "erros"}), "Ana Souza")

        resposta = self.client.post(url, {"acao": "confirmar"}, follow=True)
        self.assertRedirects(resposta, reverse("record-list", args=["contas"]))
        self.assertContains(resposta, "1 cliente(s) cadastrado(s)")
        self.assertContains(resposta, "1 linha(s) com erro")
        self.assertEqual(Conta.objects.get().nome, "Ana Souza")
        self.assertNotIn("importacao_clientes", self.client.session)

    def test_cancelar(self):
        self.client.force_login(self.gerente)
        url = reverse("clientes-importar")
        self.client.post(url, {"acao": "enviar", "arquivo": planilha([linha(nome="Ana", documento="52998224725")])})
        self.client.post(url, {"acao": "cancelar"})
        self.assertNotIn("importacao_clientes", self.client.session)
        self.assertEqual(Conta.objects.count(), 0)

    def test_arquivo_invalido(self):
        self.client.force_login(self.gerente)
        resposta = self.client.post(
            reverse("clientes-importar"),
            {"acao": "enviar", "arquivo": SimpleUploadedFile("x.pdf", b"%PDF")},
            follow=True,
        )
        self.assertContains(resposta, ".xlsx (Excel) ou .csv")
