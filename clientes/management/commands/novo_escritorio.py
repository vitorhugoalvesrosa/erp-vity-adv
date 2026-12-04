import getpass
import os

from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django_tenants.utils import tenant_context

from clientes.models import Dominio, Escritorio
from clientes.services import adicionar_dominios, normalizar_dominio, validar_schema
from core.access_control import ADMIN_GROUP, setup_access_groups

SENHA_ENV = "ERP_NOVO_ESCRITORIO_SENHA"


class Command(BaseCommand):
    help = "Cria um escritório: schema com todas as tabelas, domínio e o usuário administrador."

    def add_arguments(self, parser):
        parser.add_argument("schema", help="Identificador do escritório no banco, ex.: silva_adv")
        parser.add_argument("--nome", required=True, help="Nome exibido do escritório")
        parser.add_argument(
            "--dominio",
            action="append",
            required=True,
            help="Endereço do escritório, ex.: silva.seudominio.com.br (pode repetir)",
        )
        parser.add_argument("--admin", default="admin", help="Usuário administrador (padrão: admin)")
        parser.add_argument("--email", default="", help="E-mail do administrador")

    def handle(self, *args, schema, nome, dominio, admin, email, **options):
        schema = schema.strip().lower()
        dominios = [normalizar_dominio(item) for item in dominio if normalizar_dominio(item)]
        try:
            validar_schema(schema)
        except ValidationError as error:
            raise CommandError(error.messages[0])
        connection.set_schema_to_public()
        if Escritorio.objects.filter(schema_name=schema).exists():
            raise CommandError(f'Já existe um escritório com o schema "{schema}".')
        usados = list(Dominio.objects.filter(domain__in=dominios).values_list("domain", flat=True))
        if usados:
            raise CommandError("Domínio já usado por outro escritório: " + ", ".join(usados))

        senha = self._pedir_senha(admin)

        escritorio = Escritorio(schema_name=schema, nome=nome.strip())
        escritorio.save(verbosity=options["verbosity"])  # cria o schema e aplica as migrations
        adicionar_dominios(escritorio, dominios)

        with tenant_context(escritorio), transaction.atomic():
            grupos = setup_access_groups()
            usuario = get_user_model()(username=admin, email=email, is_staff=True, is_superuser=True)
            usuario.set_password(senha)
            usuario.save()
            usuario.groups.set([grupos[ADMIN_GROUP]])
        connection.set_schema_to_public()

        self.stdout.write(
            self.style.SUCCESS(
                f'Escritório "{escritorio.nome}" criado em {", ".join(dominios)} '
                f'com o administrador "{admin}".'
            )
        )

    def _pedir_senha(self, usuario):
        User = get_user_model()
        senha = os.environ.get(SENHA_ENV, "")
        if not senha:
            senha = getpass.getpass(f"Senha do administrador {usuario}: ")
            if senha != getpass.getpass("Repita a senha: "):
                raise CommandError("As senhas não conferem.")
        try:
            password_validation.validate_password(senha, user=User(username=usuario))
        except ValidationError as error:
            raise CommandError("Senha fraca: " + " ".join(error.messages))
        return senha
