from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from pypdf import PdfReader

from core.access_control import setup_access_groups
from core.relatorios import Relatorio, gerar_pdf, gerar_xlsx
from core.views import MODULES
from crm.models import AnexoCliente, Conta, Proposta
from financeiro.models import ContaPagar
from juridico.models import Processo, Publicacao


def planilha(resposta):
    return load_workbook(BytesIO(resposta.content)).active


def valores(aba):
    return [[c for c in linha] for linha in aba.iter_rows(values_only=True)]


def texto_pdf(resposta):
    return "\n".join(pagina.extract_text() for pagina in PdfReader(BytesIO(resposta.content)).pages)


class GeradorTests(TestCase):
    def relatorio(self, **extra):
        return Relatorio(
            titulo="Teste",
            colunas=[("Nome", "text"), ("Data", "date"), ("Valor", "currency")],
            linhas=[["Ana", date(2025, 1, 2), Decimal("10.50")], ["Bia", None, Decimal("5")]],
            filtros=["Busca: a"],
            **extra,
        )

    def test_xlsx_com_total_e_formatos(self):
        aba = load_workbook(BytesIO(gerar_xlsx(self.relatorio()))).active
        linhas = valores(aba)
        self.assertEqual(linhas[0][0], "Teste")
        self.assertEqual(linhas[2][0], "Filtros: Busca: a")
        self.assertEqual(linhas[4][:3], ["Nome", "Data", "Valor"])
        self.assertEqual(linhas[5][0], "Ana")
        self.assertEqual(linhas[5][2], 10.5)
        self.assertEqual(linhas[7][0], "Total")
        self.assertEqual(linhas[7][2], 15.5)
        self.assertEqual(aba["C6"].number_format, '"R$" #,##0.00')

    def test_pdf(self):
        texto = "\n".join(p.extract_text() for p in PdfReader(BytesIO(gerar_pdf(self.relatorio()))).pages)
        self.assertIn("Teste", texto)
        self.assertIn("R$ 10,50", texto)
        self.assertIn("R$ 15,50", texto)
        self.assertIn("02/01/2025", texto)

    def test_aviso_de_corte(self):
        aba = load_workbook(BytesIO(gerar_xlsx(self.relatorio(total_registros=5000)))).active
        self.assertTrue(any("Mostrando 2 de 5000" in str(c) for linha in valores(aba) for c in linha if c))

    def test_vazio(self):
        vazio = Relatorio(titulo="Nada", colunas=[("A", "text"), ("B", "currency")])
        self.assertIn("Nenhum registro", PdfReader(BytesIO(gerar_pdf(vazio))).pages[0].extract_text())
        gerar_xlsx(vazio)


class RelatoriosTelasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        setup_access_groups()
        users = get_user_model().objects
        cls.admin = users.create_superuser("rel-admin", password="test-password", first_name="Rita")
        cls.ana = Conta.objects.create(nome="Ana Souza", documento="52998224725", tipo_pessoa="pf")
        cls.bia = Conta.objects.create(nome="Beatriz Lima", documento="11144477735", tipo_pessoa="pf")
        Proposta.objects.create(conta=cls.ana, valor_total=Decimal("1000.00"), data_validade=date(2030, 1, 1))
        Proposta.objects.create(conta=cls.bia, valor_total=Decimal("250.00"), data_validade=date(2030, 1, 1))
        processo = Processo.objects.create(
            numero_cnj="0000009-02.2025.8.19.0001", titulo="Ação", cliente=cls.ana, tribunal="TJRJ", responsavel=cls.admin,
        )
        Publicacao.objects.create(processo=processo, monitoramento="x", tribunal="TJRJ", titulo="Pendente", conteudo="c", publicada_em=date(2025, 1, 1))
        Publicacao.objects.create(processo=processo, monitoramento="x", tribunal="TJRJ", titulo="Já tratada", conteudo="c", publicada_em=date(2025, 1, 2), processada=True)

    def setUp(self):
        self.client.force_login(self.admin)

    def test_todas_as_listagens_geram_excel_e_pdf(self):
        for module in MODULES:
            for formato in ("xlsx", "pdf"):
                with self.subTest(module=module, formato=formato):
                    resposta = self.client.get(reverse("record-report", args=[module, formato]))
                    self.assertEqual(resposta.status_code, 200)
                    self.assertTrue(resposta.content)

    def test_listagem_mostra_botoes_com_filtros(self):
        pagina = self.client.get(reverse("record-list", args=["contas"]), {"q": "Ana", "page": "1"})
        self.assertContains(pagina, reverse("record-report", args=["contas", "xlsx"]) + "?q=Ana")
        self.assertNotContains(pagina, "?q=Ana&amp;page=")

    def test_relatorio_respeita_busca(self):
        linhas = valores(planilha(self.client.get(reverse("record-report", args=["propostas", "xlsx"]), {"q": "Ana"})))
        dados = [linha for linha in linhas if linha[0] in ("Ana Souza", "Beatriz Lima")]
        self.assertEqual([linha[0] for linha in dados], ["Ana Souza"])
        self.assertEqual(dados[0][1], 1000.0)
        self.assertIn("Filtros: Busca: Ana", [linha[0] for linha in linhas])

    def test_relatorio_respeita_filtro_de_publicacoes(self):
        texto = texto_pdf(self.client.get(reverse("record-report", args=["publicacoes", "pdf"]), {"status": "pendentes"}))
        self.assertIn("Pendente", texto)
        self.assertNotIn("Já tratada", texto)
        self.assertIn("Aba: Não tratadas", texto)

    def test_pdf_tem_total_de_valores(self):
        self.assertIn("R$ 1.250,00", texto_pdf(self.client.get(reverse("record-report", args=["propostas", "pdf"]))))

    def test_permissao_e_formato(self):
        self.assertEqual(self.client.get(reverse("record-report", args=["contas", "doc"])).status_code, 404)
        sem_perfil = get_user_model().objects.create_user("rel-sem-perfil", password="x")
        self.client.force_login(sem_perfil)
        for url in (
            reverse("record-report", args=["contas", "xlsx"]),
            reverse("contas-pagar-relatorio", args=["pdf"]),
            reverse("cobrancas-relatorio", args=["xlsx"]),
            reverse("documentos-relatorio", args=["pdf"]),
        ):
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_contas_a_pagar(self):
        hoje = timezone.localdate()
        ContaPagar.objects.create(descricao="Aluguel", valor=Decimal("2000"), data_vencimento=hoje - timedelta(days=2))
        ContaPagar.objects.create(descricao="Contador", valor=Decimal("500"), data_vencimento=hoje + timedelta(days=20))
        self.assertContains(self.client.get(reverse("contas-pagar")), reverse("contas-pagar-relatorio", args=["xlsx"]))
        linhas = valores(planilha(self.client.get(reverse("contas-pagar-relatorio", args=["xlsx"]), {"f": "atrasadas"})))
        descricoes = [linha[1] for linha in linhas if linha[1] in ("Aluguel", "Contador")]
        self.assertEqual(descricoes, ["Aluguel"])
        self.assertIn("Filtros: Situação: Atrasadas", [linha[0] for linha in linhas])

    def test_cobrancas(self):
        self.assertContains(self.client.get(reverse("cobrancas")), reverse("cobrancas-relatorio", args=["pdf"]))
        self.assertEqual(self.client.get(reverse("cobrancas-relatorio", args=["pdf"])).status_code, 200)

    def test_documentos(self):
        AnexoCliente.objects.create(conta=self.ana, nome_arquivo="rg.pdf", categoria="identidade", conteudo=b"x")
        AnexoCliente.objects.create(conta=self.bia, nome_arquivo="foto.png", conteudo=b"x")
        self.assertContains(self.client.get(reverse("documentos-central")), reverse("documentos-relatorio", args=["xlsx"]))
        linhas = valores(planilha(self.client.get(reverse("documentos-relatorio", args=["xlsx"]), {"categoria": "identidade"})))
        self.assertIn(("Ana Souza", "52998224725", "Documento de identidade (RG/CNH)", "rg.pdf"), [tuple(l[:4]) for l in linhas])
        self.assertNotIn("Beatriz Lima", [l[0] for l in linhas])


class RelatoriosOutrasTelasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        setup_access_groups()
        users = get_user_model().objects
        cls.admin = users.create_superuser("rel2-admin", password="test-password", first_name="Rita")
        cls.cliente = Conta.objects.create(nome="Ana Souza", documento="52998224725", tipo_pessoa="pf")
        cls.processo = Processo.objects.create(
            numero_cnj="0000010-02.2025.8.19.0001", titulo="Cobrança", cliente=cls.cliente, tribunal="TJRJ",
            responsavel=cls.admin, valor_causa=Decimal("15000"),
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def test_telas_tem_botoes_e_geram(self):
        for tela, relatorio in (
            ("agenda", "agenda-relatorio"),
            ("pecas", "pecas-relatorio"),
            ("assinaturas", "assinaturas-relatorio"),
            ("publicacoes-lista", "publicacoes-relatorio"),
            ("processos-lista", "processos-relatorio"),
        ):
            with self.subTest(tela=tela):
                url_tela = reverse("record-list", args=[tela.split("-")[0]]) if tela.endswith("-lista") else reverse(tela)
                self.assertContains(self.client.get(url_tela), reverse(relatorio, args=["xlsx"]))
                for formato in ("xlsx", "pdf"):
                    self.assertEqual(self.client.get(reverse(relatorio, args=[formato])).status_code, 200)

    def test_agenda_lista_eventos_do_periodo(self):
        from juridico.models import Prazo, Tarefa

        hoje = timezone.localdate()
        Prazo.objects.create(processo=self.processo, titulo="Contestação", responsavel=self.admin, data_vencimento=hoje)
        Tarefa.objects.create(titulo="Ligar para cliente", responsavel=self.admin, vencimento=hoje + timedelta(days=60))
        linhas = valores(planilha(self.client.get(reverse("agenda-relatorio", args=["xlsx"]), {"visao": "dia", "data": hoje.isoformat()})))
        titulos = [l[3] for l in linhas if l[2] in ("Prazo", "Tarefa")]
        self.assertEqual(titulos, ["Contestação"])
        self.assertTrue(any(str(l[0]).startswith("Filtros: Período") for l in linhas))

    def test_ficha_do_processo(self):
        from juridico.models import Movimentacao

        Movimentacao.objects.create(processo=self.processo, data=date(2025, 2, 1), descricao="Juntada de petição")
        AnexoCliente.objects.create(conta=self.cliente, processo=self.processo, nome_arquivo="inicial.pdf", categoria="processual", conteudo=b"x")
        self.assertContains(self.client.get(reverse("processo-ai", args=[self.processo.pk])), reverse("processo-ficha-pdf", args=[self.processo.pk]))
        resposta = self.client.get(reverse("processo-ficha-pdf", args=[self.processo.pk]))
        self.assertEqual(resposta["Content-Type"], "application/pdf")
        texto = texto_pdf(resposta)
        for trecho in ("0000010-02.2025.8.19.0001", "Ana Souza", "R$ 15.000,00", "Movimentações", "Juntada de petição", "Documentos", "inicial.pdf", "Prazos"):
            self.assertIn(trecho, texto)

    def test_ficha_respeita_permissoes(self):
        sem = get_user_model().objects.create_user("rel2-sem", password="x")
        self.client.force_login(sem)
        self.assertEqual(self.client.get(reverse("processo-ficha-pdf", args=[self.processo.pk])).status_code, 403)


class RelatoriosUsuariosEImportacaoTests(TestCase):
    """Usuários e conferência da importação de clientes em Excel e PDF."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("rel-chefe", "c@example.com", "Admin-Forte-2026!")
        get_user_model().objects.create_user("rel-ana", "ana@example.com", "Senha-Forte-2026!", first_name="Ana")

    def setUp(self):
        self.client.force_login(self.admin)

    def test_usuarios_exporta(self):
        self.assertContains(self.client.get(reverse("usuarios")), reverse("usuarios-relatorio", args=["xlsx"]))
        linhas = valores(planilha(self.client.get(reverse("usuarios-relatorio", args=["xlsx"]))))
        self.assertTrue(any("rel-ana" in linha for linha in linhas), linhas)
        resposta = self.client.get(reverse("usuarios-relatorio", args=["pdf"]))
        self.assertTrue(resposta.content.startswith(b"%PDF"))

    def test_usuarios_so_para_administrador(self):
        self.client.force_login(get_user_model().objects.get(username="rel-ana"))
        self.assertEqual(self.client.get(reverse("usuarios-relatorio", args=["xlsx"])).status_code, 403)

    def test_conferencia_da_importacao_exporta_sem_perder_a_planilha(self):
        from core.test_importacao import linha, planilha as planilha_importacao

        Conta.objects.create(nome="Ana antiga", documento="52998224725")
        url = reverse("clientes-importar")
        relatorio = reverse("clientes-importar-relatorio", args=["xlsx"])
        # Sem planilha enviada, volta para a tela de importação.
        self.assertRedirects(self.client.get(relatorio), url)
        arquivo = planilha_importacao([
            linha(nome="Bia Lima", documento="111.444.777-35"),
            linha(nome="Ana de novo", documento="529.982.247-25"),
            linha(nome="", documento="1"),
        ])
        self.client.post(url, {"acao": "enviar", "arquivo": arquivo})
        self.assertContains(self.client.get(url), relatorio)
        linhas = valores(planilha(self.client.get(relatorio)))
        self.assertTrue(any(l[2:3] == ["Bia Lima"] and l[1] == "Novo" for l in linhas), linhas)
        self.assertTrue(any(l[2:3] == ["Ana de novo"] and l[1] == "Já cadastrado" for l in linhas), linhas)
        self.assertTrue(any(l[1] == "Erro" and "Nome em branco." in (l[7] or "") for l in linhas), linhas)
        so_erros = valores(planilha(self.client.get(relatorio, {"ver": "erros"})))
        self.assertFalse(any(l[2:3] == ["Bia Lima"] for l in so_erros), so_erros)
        pdf = self.client.get(reverse("clientes-importar-relatorio", args=["pdf"]))
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        # A planilha continua na sessão: dá para confirmar depois de baixar o relatório.
        self.client.post(url, {"acao": "confirmar"})
        self.assertTrue(Conta.objects.filter(nome="Bia Lima").exists())
