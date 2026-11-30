from django.test import SimpleTestCase

from .teor import limpar_teor

# Trecho real do formato do DJEN (TJRJ), como apareceu na consulta salva.
TEOR = (
    "&emsp;</header><section><b>Procedimento Comum C&iacute;vel N&ordm; 3249708-68.2026.8.19.0001/RJ</b></section>"
    "<section><b><table><tr><td>AUTOR</td><td>: SANDRA REGINA TOBIAS DE SOUZA</td></tr>"
    "<tr><td>ADVOGADO(A)</td><td>: KATIA MILENY BENITES PEREIRA DA SILVA (OAB RJ184436)</td></tr></table></b></section>"
    '<section><p align="center">DESPACHO/DECIS&Atilde;O</p></section>'
    "<section><p>Para a aprecia&ccedil;&atilde;o do pedido de gratuidade de justi&ccedil;a, traga a parte autora, "
    "em at&eacute; quinze dias, os seguintes documentos:&nbsp;</p>"
    "<ul><li><span>&nbsp;c&oacute;pia da &uacute;ltima declara&ccedil;&atilde;o</span></li><li>&nbsp;comprovante de renda.</li></ul>"
    "<p>Intime-se.&nbsp;&nbsp;</p></section>"
)


class LimparTeorTests(SimpleTestCase):
    def test_html_do_djen_vira_texto_legivel(self):
        self.assertEqual(
            limpar_teor(TEOR),
            "Procedimento Comum Cível Nº 3249708-68.2026.8.19.0001/RJ\n\n"
            "AUTOR: SANDRA REGINA TOBIAS DE SOUZA\n"
            "ADVOGADO(A): KATIA MILENY BENITES PEREIRA DA SILVA (OAB RJ184436)\n\n"
            "DESPACHO/DECISÃO\n\n"
            "Para a apreciação do pedido de gratuidade de justiça, traga a parte autora, em até quinze dias, "
            "os seguintes documentos:\n\n"
            "• cópia da última declaração\n"
            "• comprovante de renda.\n\n"
            "Intime-se.",
        )

    def test_html_escapado_e_texto_simples(self):
        self.assertEqual(limpar_teor("&lt;p&gt;Cite-se.&lt;/p&gt;&lt;p&gt;Int.&lt;/p&gt;"), "Cite-se.\n\nInt.")
        self.assertEqual(limpar_teor("Linha 1\nLinha 2"), "Linha 1\nLinha 2")
        self.assertEqual(limpar_teor(None), "")


class EstruturarTeorTests(SimpleTestCase):
    TJSP = (
        "Processo 0008381-11.2025.8.26.0005 (apensado ao processo 1019021-27.2023.8.26.0005) (processo principal "
        "1019021-27.2023.8.26.0005) - Cumprimento de sentença - Defeito, nulidade ou anulação - Antonio Sobral da "
        "Silva - - Lucia Barros da Silva - Banco Bradesco S.A. - - Matheus Correia - Vistos. Manifeste-se o autor em "
        "termos de prosseguimento. Prazo: 15 dias. Int. - ADV: RENATA DA SILVA CAMPOS (OAB 302879/SP), KÁTIA MILENY "
        "BENITES PEREIRA DA SILVA (OAB 184436/RJ), BERNARDO BUOSI (OAB 137357/MG), BERNARDO BUOSI (OAB 137357/MG)"
    )

    def test_separa_cabecalho_despacho_e_advogados(self):
        from .teor import estruturar_teor

        r = estruturar_teor(self.TJSP, oab_destaque="OAB/RJ 184436")
        self.assertEqual(r["cabecalho"][0][:40], "Processo 0008381-11.2025.8.26.0005 (apen")
        self.assertIn("Cumprimento de sentença", r["cabecalho"])
        self.assertIn("Banco Bradesco S.A.", r["cabecalho"])
        self.assertTrue(r["paragrafos"][0].startswith("Vistos. Manifeste-se o autor"))
        self.assertIn('<mark class="pub-prazo">Prazo: 15 dias</mark>', r["paragrafos"][0])
        self.assertEqual((r["prazo_dias"], r["prazo_texto"]), (15, "Prazo: 15 dias"))
        self.assertEqual(len(r["advogados"]), 3)  # repetido aparece uma vez
        self.assertEqual([a["destaque"] for a in r["advogados"]], [False, True, False])

    def test_prazo_por_extenso_e_texto_sem_cabecalho(self):
        from .teor import estruturar_teor

        r = estruturar_teor("DESPACHO\n\nIntime-se a parte autora para, no prazo de quinze (15) dias, juntar <docs>.")
        self.assertEqual(r["cabecalho"], [])
        self.assertEqual(r["prazo_dias"], 15)
        self.assertIn("&lt;docs&gt;", r["paragrafos"][1])  # escapa HTML do texto

    def test_titulo_legivel(self):
        from .teor import titulo_legivel

        self.assertEqual(titulo_legivel("Intimação · CUMPRIMENTO DE SENTENçA"), "Intimação · Cumprimento de sentença")
        self.assertEqual(titulo_legivel("Intimação · Procedimento Comum Cível"), "Intimação · Procedimento Comum Cível")
