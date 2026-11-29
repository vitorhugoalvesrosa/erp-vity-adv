from django.core.management.base import BaseCommand

from juridico.datajud import sincronizar_todos


class Command(BaseCommand):
    help = "Atualiza pelo DataJud (CNJ) as movimentações dos processos ativos, de qualquer tribunal do Brasil."

    def add_arguments(self, parser):
        parser.add_argument("--limite", type=int, default=500)

    def handle(self, *args, **options):
        r = sincronizar_todos(limite=options["limite"])
        self.stdout.write(self.style.SUCCESS(f"{r['processos']} processo(s), {r['novas']} movimentação(ões) nova(s), {r['erros']} erro(s)."))
