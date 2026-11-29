"""Ajusta o histórico de migrations de bancos que aplicaram migrations com o nome antigo.

No DEV, as migrations da agenda recorrente e da fila de publicações nasceram como
juridico 0008/0009. Ao juntar com a produção, que já tinha outras 0008/0009, elas
viraram 0010/0011. Um banco que aplicou os nomes antigos já tem essas colunas, mas
não tem as 0008/0009 da produção. Este comando:

1. esquece os nomes antigos no histórico (``django_migrations``);
2. aplica de verdade as 0008/0009 da produção;
3. marca 0010/0011 como aplicadas (``--fake``), porque as colunas já existem.

Tudo roda numa transação. Em bancos sem os nomes antigos (inclusive a produção), não
faz nada.
"""

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder

APP = "juridico"
# nome antigo -> nome novo
RENOMEADAS = {
    "0008_tarefa_recorrencia": "0010_tarefa_recorrencia",
    "0009_audiencia_tipo_publicacao_djen": "0011_audiencia_tipo_publicacao_djen",
}
ANTERIOR = "0009_integracoes_assinaturas"  # última migration da produção antes das renomeadas


class Command(BaseCommand):
    help = "Ajusta o histórico das migrations do jurídico renomeadas ao juntar DEV e produção."

    def handle(self, *args, **options):
        recorder = MigrationRecorder(connection)
        if not recorder.has_table():
            return
        antigas = set(
            recorder.migration_qs.filter(app=APP, name__in=RENOMEADAS).values_list("name", flat=True)
        )
        if not antigas:
            self.stdout.write("Histórico de migrations já está com os nomes atuais.")
            return

        self.stdout.write(f"Ajustando o histórico: {', '.join(sorted(antigas))}.")
        with transaction.atomic():
            recorder.migration_qs.filter(app=APP, name__in=antigas).delete()
            call_command("migrate", APP, ANTERIOR, interactive=False, verbosity=1)
            ultima = max(RENOMEADAS[nome] for nome in antigas)
            call_command("migrate", APP, ultima, fake=True, interactive=False, verbosity=1)
        self.stdout.write(self.style.SUCCESS("Histórico ajustado; as colunas existentes foram mantidas."))
