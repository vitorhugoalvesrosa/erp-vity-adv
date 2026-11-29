from django.core.management.base import BaseCommand

from financeiro.cobranca import CobrancaErro, configuracao_ativa, sincronizar_abertas


class Command(BaseCommand):
    help = "Consulta no banco as cobranças em aberto e dá baixa nas pagas (complementa o webhook)."

    def handle(self, *args, **options):
        try:
            configuracao_ativa()
        except CobrancaErro as exc:
            self.stdout.write(str(exc))
            return
        resultado = sincronizar_abertas()
        self.stdout.write(self.style.SUCCESS(
            f"{resultado['verificadas']} verificada(s), {resultado['pagas']} paga(s), {resultado['erros']} erro(s)."
        ))
