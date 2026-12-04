"""Rotas do domínio público (sem escritório): só o painel de escritórios."""

from django.http import HttpResponse
from django.urls import path

from .admin import painel_geral


def inicio(request):
    return HttpResponse(
        "ERP Vity ADV. Acesse pelo endereço do seu escritório.",
        content_type="text/plain; charset=utf-8",
    )


urlpatterns = [
    path("painel/", painel_geral.urls),
    path("", inicio),
]
