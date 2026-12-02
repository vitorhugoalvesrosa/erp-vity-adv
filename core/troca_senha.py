"""Troca de senha obrigatória no primeiro acesso.

Quem recebe a senha do administrador (cadastro novo ou redefinição) só usa o
sistema depois de escolher uma senha própria.
"""

import secrets

from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.shortcuts import redirect, render
from django.urls import Resolver404, resolve
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters

from core.models import TrocaSenhaObrigatoria, exigir_troca_de_senha, precisa_trocar_senha

# Sem caracteres que se confundem ao ditar ou ler (0/O, 1/l/I).
_ALFABETO_SENHA = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"


def gerar_senha_provisoria(tamanho=12):
    return "".join(secrets.choice(_ALFABETO_SENHA) for _ in range(tamanho))


def redefinir_com_senha_provisoria(user):
    """Troca a senha por uma provisória e exige a troca no próximo acesso.

    Só para quem não é administrador. Devolve a senha, que não fica guardada.
    """
    if user.is_superuser:
        raise ValueError("Administradores não usam senha provisória.")
    senha = gerar_senha_provisoria()
    user.set_password(senha)
    user.save(update_fields=["password"])
    exigir_troca_de_senha(user)
    return senha

# Rotas liberadas enquanto a troca está pendente.
ROTAS_LIBERADAS = {
    "trocar-senha",
    "logout",
    "login",
    "company-logo",
    "admin:logout",
    "admin:jsi18n",
}


class TrocaSenhaObrigatoriaMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (
            user is not None
            and user.is_authenticated
            and not self._liberada(request.path_info)
            and precisa_trocar_senha(user)
        ):
            return redirect("trocar-senha")
        return self.get_response(request)

    @staticmethod
    def _liberada(path):
        try:
            return resolve(path).view_name in ROTAS_LIBERADAS
        except Resolver404:
            return False


class TrocaSenhaForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["old_password"].label = "Senha atual (a provisória)"
        for name, field in self.fields.items():
            field.widget.attrs.update(
                {
                    "class": "form-control",
                    "autocomplete": "current-password" if name == "old_password" else "new-password",
                }
            )

    def clean(self):
        cleaned = super().clean()
        atual = cleaned.get("old_password")
        nova = cleaned.get("new_password1")
        if atual and nova and atual == nova:
            self.add_error("new_password1", "A nova senha precisa ser diferente da atual.")
        return cleaned


@sensitive_post_parameters()
@never_cache
@login_required
def trocar_senha(request):
    obrigatoria = precisa_trocar_senha(request.user)
    form = TrocaSenhaForm(request.user, request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        TrocaSenhaObrigatoria.objects.filter(user=user).delete()
        messages.success(request, "Senha alterada. Use a nova senha nos próximos acessos.")
        return redirect("home")
    for nome in form.errors:
        if nome in form.fields:
            form.fields[nome].widget.attrs["aria-invalid"] = "true"
    return render(
        request,
        "core/auth/trocar_senha.html",
        {"form": form, "obrigatoria": obrigatoria},
    )
