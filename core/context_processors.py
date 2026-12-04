from django.conf import settings
from django.db import connection
from django_tenants.utils import get_public_schema_name

from .models import CompanyProfile


def no_schema_publico():
    """O schema público (painel de escritórios) não tem as tabelas do ERP."""
    return getattr(connection, "schema_name", None) == get_public_schema_name()


def company_profile(request):
    profile = None if no_schema_publico() else CompanyProfile.objects.defer("logo_data").first()
    return {
        "painel_publico": no_schema_publico(),
        "ambiente_dev": getattr(settings, "AMBIENTE_DEV", False),
        "company_profile": profile,
        "sidebar_color": profile.sidebar_color if profile else "#0D3B45",
        "company_display_name": (
            profile.trade_name or profile.legal_name if profile else "ERP Vity ADV"
        ),
    }