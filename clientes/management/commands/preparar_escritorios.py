import os

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django_tenants.utils import get_public_schema_name, tenant_context

from clientes.models import Escritorio
from clientes.services import (
    adicionar_dominios,
    banco_no_formato_antigo,
    mover_publico_para_schema,
    validar_schema,
)
from clientes.tenancy import schema_inicial


# Nome do escritório inicial quando ERP_ESCRITORIO_INICIAL_NOME não está configurada.
NOME_INICIAL_PADRAO = "ERP VITY ADV - Benites Silva"
NOMES_ANTIGOS = {"Escritório principal"}


def _lista_do_ambiente(nome, padrao=""):
    return [item.strip() for item in os.getenv(nome, padrao).split(",") if item.strip()]


class Command(BaseCommand):
    help = (
        "Prepara o banco no start do serviço: converte o banco de escritório único, "
        "aplica as migrations em todos os escritórios e atualiza os grupos de acesso."
    )

    def handle(self, *args, **options):
        inicial = schema_inicial()
        try:
            validar_schema(inicial)
        except ValidationError as error:
            raise CommandError(f"ERP_ESCRITORIO_INICIAL_SCHEMA inválido: {error.messages[0]}")

        connection.set_schema_to_public()
        if banco_no_formato_antigo():
            self.stdout.write(f'Banco de escritório único encontrado; movendo para o schema "{inicial}".')
            try:
                total = mover_publico_para_schema(inicial)
            except ValidationError as error:
                raise CommandError(error.messages[0])
            self.stdout.write(self.style.SUCCESS(f"{total} tabelas movidas para \"{inicial}\"."))

        call_command("migrate_schemas", shared=True, interactive=False, verbosity=1)

        escritorio = self._garantir_escritorio_inicial(inicial)
        self._garantir_painel_publico()

        call_command("migrate_schemas", tenant=True, interactive=False, verbosity=1)

        for item in Escritorio.objects.exclude(schema_name=get_public_schema_name()):
            with tenant_context(item):
                call_command("setup_access_control")
        # As senhas temporárias do ambiente valem só para o escritório inicial.
        with tenant_context(escritorio):
            call_command("bootstrap_erp_users")
        connection.set_schema_to_public()

    def _garantir_escritorio_inicial(self, schema):
        nome_do_ambiente = os.getenv("ERP_ESCRITORIO_INICIAL_NOME", "").strip()
        nome = nome_do_ambiente or NOME_INICIAL_PADRAO
        escritorio = Escritorio.objects.filter(schema_name=schema).first()
        if escritorio is None:
            escritorio = Escritorio(schema_name=schema, nome=nome)
            escritorio.save()
            self.stdout.write(self.style.SUCCESS(f'Escritório inicial "{nome}" cadastrado.'))
        elif escritorio.nome != nome and (nome_do_ambiente or escritorio.nome in NOMES_ANTIGOS):
            # A variável de ambiente manda no nome: trocar o valor renomeia no próximo deploy.
            antigo, escritorio.nome = escritorio.nome, nome
            escritorio.save(update_fields=["nome"])
            self.stdout.write(self.style.SUCCESS(f'Escritório inicial renomeado de "{antigo}" para "{nome}".'))

        # O domínio do Render vale sempre; ERP_ESCRITORIO_INICIAL_DOMINIOS acrescenta os
        # domínios próprios (ex.: erp.seuescritorio.com.br) em vez de substituí-lo.
        dominios = _lista_do_ambiente("RENDER_EXTERNAL_HOSTNAME") + _lista_do_ambiente(
            "ERP_ESCRITORIO_INICIAL_DOMINIOS"
        )
        if not dominios:
            dominios = ["localhost", "127.0.0.1"]
        for conflito in adicionar_dominios(escritorio, dominios):
            self.stderr.write(f"O domínio {conflito} já pertence a outro escritório; mantido como está.")
        return escritorio

    def _garantir_painel_publico(self):
        """Liga ERP_DOMINIO_PUBLICO ao schema público, onde fica /painel/."""
        dominio = os.getenv("ERP_DOMINIO_PUBLICO", "").strip()
        if not dominio:
            return
        publico = Escritorio.objects.filter(schema_name=get_public_schema_name()).first()
        if publico is None:
            publico = Escritorio(schema_name=get_public_schema_name(), nome="Painel de escritórios")
            publico.save()
        for conflito in adicionar_dominios(publico, [dominio]):
            self.stderr.write(f"O domínio {conflito} já pertence a um escritório; o painel não foi ligado.")
