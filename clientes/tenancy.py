"""Utilitários para saber em qual escritório (schema) a requisição está."""

import os

from django.db import connection

SCHEMA_INICIAL_PADRAO = "principal"


def schema_inicial():
    """Schema do escritório que já existia antes do modo multiescritório."""
    return (
        os.getenv("ERP_ESCRITORIO_INICIAL_SCHEMA", "").strip().lower()
        or SCHEMA_INICIAL_PADRAO
    )


def schema_atual():
    return getattr(connection, "schema_name", "")


def usa_configuracao_do_ambiente():
    """As variáveis de ambiente (SMTP, WhatsApp, IA) valem só para o escritório inicial.

    Sem esta trava, um escritório novo que ainda não cadastrou as próprias credenciais
    enviaria e-mails e mensagens de WhatsApp em nome do escritório inicial.
    """
    return schema_atual() == schema_inicial()
