"""Usuários do escritório: lista e redefinição de senha pelo administrador."""

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from core.models import TrocaSenhaObrigatoria
from core.relatorios import Relatorio, resposta_relatorio
from core.troca_senha import redefinir_com_senha_provisoria


def _somente_admin(request):
    if not request.user.is_superuser:
        raise PermissionDenied


def _usuarios():
    return (
        get_user_model()
        .objects.annotate(
            troca_pendente=Exists(TrocaSenhaObrigatoria.objects.filter(user=OuterRef("pk")))
        )
        .prefetch_related("groups")
        .order_by("-is_active", "first_name", "username")
    )


def _pagina(request, resultado=None):
    usuarios = _usuarios()
    return render(
        request,
        "core/usuarios.html",
        {
            "page_title": "Usuários",
            "active_module": "administration",
            "usuarios": usuarios,
            "resultado": resultado,
        },
    )


@never_cache
@login_required
def usuarios(request):
    _somente_admin(request)
    return _pagina(request)


@never_cache
@login_required
def usuarios_relatorio(request, formato):
    _somente_admin(request)
    relatorio = Relatorio(
        titulo="Usuários",
        colunas=[
            ("Nome", "text"), ("Usuário", "text"), ("E-mail", "text"), ("Perfil", "text"),
            ("Último acesso", "datetime"), ("Situação", "text"),
        ],
        linhas=[
            [
                u.get_full_name(), u.username, u.email,
                "Administrador" if u.is_superuser else ", ".join(g.name for g in u.groups.all()),
                u.last_login,
                "Inativo" if not u.is_active else "Aguardando nova senha" if u.troca_pendente else "Ativo",
            ]
            for u in _usuarios()
        ],
        usuario=request.user,
    )
    return resposta_relatorio(relatorio, formato)


@never_cache
@require_POST
@login_required
def redefinir_senha(request, pk):
    _somente_admin(request)
    usuario = get_object_or_404(get_user_model(), pk=pk)
    if usuario.is_superuser:
        raise PermissionDenied
    senha = redefinir_com_senha_provisoria(usuario)
    # A senha só aparece nesta resposta: não fica gravada em lugar nenhum.
    return _pagina(request, {"usuario": usuario, "senha": senha})
