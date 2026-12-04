"""Criação de escritórios e migração do banco de escritório único."""

import re

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django_tenants.utils import get_public_schema_name, schema_exists

from .models import Dominio, Escritorio

NOME_SCHEMA = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
# Tabela que só existe no banco do ERP; no schema público indica o formato antigo.
TABELA_DO_ERP = "juridico_processo"


def validar_schema(schema):
    if not NOME_SCHEMA.match(schema or "") or schema == get_public_schema_name():
        raise ValidationError(
            "Use de 2 a 41 letras minúsculas, números ou _ para o schema, começando por letra."
        )


def normalizar_dominio(dominio):
    return (dominio or "").strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")


def banco_no_formato_antigo():
    """Os dados do escritório único ainda estão no schema público?"""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT to_regclass(%s) IS NOT NULL, to_regclass(%s) IS NOT NULL",
            [f"public.{TABELA_DO_ERP}", "public.clientes_escritorio"],
        )
        tem_erp, tem_escritorios = cursor.fetchone()
    return tem_erp and not tem_escritorios


def mover_publico_para_schema(schema):
    """Move todas as tabelas e sequências do schema público para `schema`.

    O schema novo fica idêntico ao banco antigo, inclusive django_migrations, e o
    schema público volta vazio para receber só o cadastro de escritórios. Tudo roda
    numa transação: se algo falhar, nada é movido.
    """
    validar_schema(schema)
    connection.set_schema_to_public()
    if schema_exists(schema):
        raise ValidationError(
            f'O schema "{schema}" já existe. Os dados antigos não foram movidos.'
        )
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(f'CREATE SCHEMA "{schema}"')
        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        tabelas = [linha[0] for linha in cursor.fetchall()]
        for tabela in tabelas:
            cursor.execute(f'ALTER TABLE public."{tabela}" SET SCHEMA "{schema}"')
        # Sequências ligadas a colunas mudam junto com a tabela; estas são as soltas.
        cursor.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'S'"
        )
        for (sequencia,) in cursor.fetchall():
            cursor.execute(f'ALTER SEQUENCE public."{sequencia}" SET SCHEMA "{schema}"')
    connection.set_schema_to_public()
    return len(tabelas)


@transaction.atomic
def adicionar_dominios(escritorio, dominios):
    """Liga os domínios ao escritório. Retorna os que já pertenciam a outro."""
    conflitos = []
    tem_principal = escritorio.domains.filter(is_primary=True).exists()
    for dominio in dominios:
        dominio = normalizar_dominio(dominio)
        if not dominio:
            continue
        existente = Dominio.objects.filter(domain=dominio).first()
        if existente:
            if existente.tenant_id != escritorio.pk:
                conflitos.append(dominio)
            continue
        Dominio.objects.create(domain=dominio, tenant=escritorio, is_primary=not tem_principal)
        tem_principal = True
    return conflitos
