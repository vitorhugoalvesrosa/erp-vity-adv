from io import StringIO

from django.core.management import call_command
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder
from django.test import TransactionTestCase


class ReconciliarMigrationsTests(TransactionTestCase):
    """Banco que aplicou as migrations do jurídico com os nomes antigos do DEV."""

    def setUp(self):
        self.recorder = MigrationRecorder(connection)
        self.qs = self.recorder.migration_qs.filter(app="juridico")

    def nomes(self):
        return set(self.qs.values_list("name", flat=True))

    def test_troca_os_nomes_antigos_pelos_novos(self):
        # Simula o DEV: as renomeadas constam com o nome antigo e as atuais não constam.
        # Migrations posteriores às renomeadas ainda não existiam no DEV naquele momento.
        self.qs.filter(name__gte="0010").delete()
        self.recorder.record_applied("juridico", "0008_tarefa_recorrencia")
        self.recorder.record_applied("juridico", "0009_audiencia_tipo_publicacao_djen")

        saida = StringIO()
        call_command("reconciliar_migrations_renomeadas", stdout=saida)

        self.assertIn("Histórico ajustado", saida.getvalue())
        nomes = self.nomes()
        self.assertTrue({"0010_tarefa_recorrencia", "0011_audiencia_tipo_publicacao_djen"} <= nomes)
        self.assertFalse({"0008_tarefa_recorrencia", "0009_audiencia_tipo_publicacao_djen"} & nomes)

    def test_banco_com_nomes_atuais_nao_muda(self):
        antes = self.nomes()
        saida = StringIO()
        call_command("reconciliar_migrations_renomeadas", stdout=saida)
        self.assertIn("já está com os nomes atuais", saida.getvalue())
        self.assertEqual(self.nomes(), antes)
