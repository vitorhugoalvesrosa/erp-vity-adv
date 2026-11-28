from django.db import models
from django_tenants.models import DomainMixin, TenantMixin


class Escritorio(TenantMixin):
    """Escritório atendido pelo sistema. Cada um tem um schema próprio no Postgres."""

    nome = models.CharField("Nome", max_length=150)
    ativo = models.BooleanField("Ativo", default=True)
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    # Ao salvar um escritório novo, o schema é criado e recebe as migrations.
    auto_create_schema = True

    class Meta:
        verbose_name = "Escritório"
        verbose_name_plural = "Escritórios"
        ordering = ["nome"]

    def __str__(self):
        return self.nome


class Dominio(DomainMixin):
    """Endereço (host) que leva ao escritório, como escritorio1.seudominio.com.br."""

    class Meta:
        verbose_name = "Domínio"
        verbose_name_plural = "Domínios"
        ordering = ["domain"]

    def __str__(self):
        return self.domain
