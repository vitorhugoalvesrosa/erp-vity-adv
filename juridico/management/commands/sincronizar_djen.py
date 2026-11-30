from django.core.management.base import BaseCommand

from juridico.djen import DJENErro, sincronizar_advogado
from juridico.models import Advogado


class Command(BaseCommand):
    help = "Busca no DJEN os processos e publicações das OABs de todos os advogados ativos (para um cron diário)."

    def add_arguments(self, parser):
        parser.add_argument("--dias", type=int, default=30, help="Período da busca, em dias (padrão: 30).")

    def handle(self, *args, **options):
        for advogado in Advogado.objects.filter(ativo=True).order_by("nome"):
            try:
                resumo = sincronizar_advogado(advogado, dias=options["dias"])
            except DJENErro as exc:
                self.stderr.write(f"{advogado.oab}: {exc}")
                continue
            self.stdout.write(
                f"{advogado.oab}: {resumo['processos']} processo(s), {resumo['novos']} novo(s), "
                f"{resumo.get('novas_publicacoes', 0)} publicação(ões) nova(s)."
            )
