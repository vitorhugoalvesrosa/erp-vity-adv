from django.contrib import admin, messages
from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import transaction
from django.template.response import TemplateResponse

from core.models import exigir_troca_de_senha, precisa_trocar_senha
from core.troca_senha import redefinir_com_senha_provisoria


class ERPAdminAuthenticationForm(AdminAuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not user.is_superuser:
            raise ValidationError("Apenas o administrador pode acessar esta área.")


class ERPAdminSite(AdminSite):
    site_header = "ERP Vity ADV · Administração"
    site_title = "ERP Vity ADV"
    index_title = "Configurações do sistema"
    login_form = ERPAdminAuthenticationForm

    def has_permission(self, request):
        return (
            request.user.is_active
            and request.user.is_staff
            and request.user.is_superuser
        )


class ERPUserAdmin(UserAdmin):
    """Usuários: quem recebe senha do administrador troca no primeiro acesso."""

    actions = ["redefinir_senha"]
    list_display = UserAdmin.list_display + ("troca_de_senha_pendente",)

    @admin.display(boolean=True, description="Troca de senha pendente")
    def troca_de_senha_pendente(self, obj):
        return precisa_trocar_senha(obj)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        # Senha definida pelo administrador no cadastro: o usuário escolhe a dele
        # no primeiro acesso.
        if not change and obj.has_usable_password():
            exigir_troca_de_senha(obj)

    def user_change_password(self, request, id, form_url=""):
        response = super().user_change_password(request, id, form_url)
        # Redirecionamento após POST = senha alterada pelo formulário do admin.
        if (
            request.method == "POST"
            and response.status_code == 302
            and str(id) != str(request.user.pk)
        ):
            user = self.get_object(request, id)
            if user is not None and user.has_usable_password():
                exigir_troca_de_senha(user)
        return response

    @admin.action(description="Redefinir senha (gera senha provisória)")
    def redefinir_senha(self, request, queryset):
        administradores = [u.get_username() for u in queryset if u.is_superuser]
        if administradores:
            self.message_user(
                request,
                "A redefinição com senha provisória vale só para usuários que não são "
                "administradores. Desmarque: " + ", ".join(administradores) + ".",
                level=messages.ERROR,
            )
            return None

        redefinidos = []
        with transaction.atomic():
            for user in queryset.order_by("username"):
                redefinidos.append((user, redefinir_com_senha_provisoria(user)))

        return TemplateResponse(
            request,
            "admin/auth/user/senhas_provisorias.html",
            {
                **self.admin_site.each_context(request),
                "title": "Senhas provisórias",
                "opts": self.model._meta,
                "redefinidos": redefinidos,
            },
        )


erp_admin_site = ERPAdminSite(name="admin")
erp_admin_site.register(get_user_model(), ERPUserAdmin)
erp_admin_site.register(Group, GroupAdmin)
