"""Roda os testes do ERP dentro de um escritório de teste.

Os testes existentes usam o host padrão "testserver". O runner cria um escritório com
esse domínio e deixa a conexão no schema dele, então os testes não precisam saber que
o sistema é multiescritório.
"""

from django.db import connection
from django.test.runner import DiscoverRunner

from clientes.tenancy import schema_inicial

TEST_DOMAINS = ("testserver",)


class EscritorioTestRunner(DiscoverRunner):
    def setup_databases(self, **kwargs):
        old_config = super().setup_databases(**kwargs)
        from clientes.models import Dominio, Escritorio

        # O escritório de teste faz o papel do escritório inicial, que é o único
        # que pode usar as credenciais das variáveis de ambiente.
        schema = schema_inicial()
        connection.set_schema_to_public()
        escritorio = Escritorio.objects.filter(schema_name=schema).first()
        if escritorio is None:
            escritorio = Escritorio(schema_name=schema, nome="Escritório de teste")
            escritorio.save(verbosity=0)
        for dominio in TEST_DOMAINS:
            Dominio.objects.get_or_create(
                domain=dominio,
                defaults={"tenant": escritorio, "is_primary": dominio == TEST_DOMAINS[0]},
            )
        connection.set_tenant(escritorio)
        return old_config

    def teardown_databases(self, old_config, **kwargs):
        connection.set_schema_to_public()
        super().teardown_databases(old_config, **kwargs)
