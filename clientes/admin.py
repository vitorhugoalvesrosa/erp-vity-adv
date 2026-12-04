from django.contrib import admin
from django.contrib.admin import AdminSite

from .models import Dominio, Escritorio


class PainelGeralSite(AdminSite):
    """Admin do schema público: só cadastra escritórios e domínios."""

    site_header = "ERP Vity ADV · Escritórios"
    site_title = "ERP Vity ADV"
    index_title = "Escritórios atendidos"

    def has_permission(self, request):
        return request.user.is_active and request.user.is_superuser


painel_geral = PainelGeralSite(name="painel_geral")


class DominioInline(admin.TabularInline):
    model = Dominio
    extra = 1


class EscritorioAdmin(admin.ModelAdmin):
    list_display = ("nome", "schema_name", "ativo", "criado_em")
    list_filter = ("ativo",)
    search_fields = ("nome", "schema_name", "domains__domain")
    inlines = [DominioInline]

    def get_readonly_fields(self, request, obj=None):
        # Renomear o schema depois de criado deixaria o escritório sem dados.
        return ("schema_name", "criado_em") if obj else ("criado_em",)


painel_geral.register(Escritorio, EscritorioAdmin)
