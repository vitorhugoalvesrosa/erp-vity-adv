import re
from pathlib import Path

from django.test import SimpleTestCase

CSS = Path(__file__).resolve().parent / "static" / "core" / "app.css"


class CSSIntegroTests(SimpleTestCase):
    """Uma chave sem fechar faz o navegador ignorar todo o CSS que vem depois (aconteceu num merge)."""

    def test_chaves_balanceadas_e_regras_no_nivel_certo(self):
        texto = re.sub(r"/\*.*?\*/", "", CSS.read_text(encoding="utf-8"), flags=re.S)
        profundidade = 0
        for numero, linha in enumerate(texto.splitlines(), 1):
            if profundidade == 1 and re.match(r"^\.[\w-]", linha) and not linha.startswith("    "):
                self.fail(f"Regra '{linha.strip()}' (linha {numero}) caiu dentro de outro bloco: falta um '}}' antes.")
            profundidade += linha.count("{") - linha.count("}")
            self.assertGreaterEqual(profundidade, 0, f"'}}' sobrando na linha {numero}")
        self.assertEqual(profundidade, 0, "Há '{' sem o '}' correspondente no app.css")
