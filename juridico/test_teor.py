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
