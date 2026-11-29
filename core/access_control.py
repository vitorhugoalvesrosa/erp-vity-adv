from django.contrib.auth.models import Group, Permission
from django.db.models import Q


ADMIN_GROUP = "Administrador"
MANAGER_GROUP = "Gerente"
OPERATOR_GROUP = "Operador"
RECEPCIONISTA_GROUP = "Recepcionista"
DIRETOR_COMERCIAL_GROUP = "Diretor comercial"
ASSISTENTE_JURIDICO_GROUP = "Assistente jurídica"
ADVOGADO_ASSOCIADO_GROUP = "Advogado associado"
BUSINESS_APP_LABELS = {"crm", "financeiro", "produtos", "pdv", "juridico"}
OPERATOR_PDV_PERMISSIONS = {
    "add_cashregister",
    "change_cashregister",
    "add_sale",
    "add_cashmovement",
}


# Perfis do escritório. Cada entrada: app -> ações permitidas em todos os modelos do app,
# mais exceções por modelo ("app.modelo": ações). Ações: view, add, change, delete.
LEITURA = ("view",)
EDICAO = ("view", "add", "change")
TOTAL = ("view", "add", "change", "delete")

PERFIS = {
    RECEPCIONISTA_GROUP: {
        "apps": {"crm": EDICAO, "juridico": LEITURA},
        "modelos": {
            "juridico.atendimento": EDICAO,
            "juridico.audiencia": EDICAO,
            "juridico.tarefa": EDICAO,
            "crm.anexocliente": EDICAO,
            "juridico.honorario": (),
            "juridico.despesa": (),
            "juridico.timesheet": (),
            "financeiro.comissaoparceiro": (),
        },
    },
    DIRETOR_COMERCIAL_GROUP: {
        "apps": {"crm": TOTAL, "produtos": TOTAL, "financeiro": TOTAL, "juridico": LEITURA},
        "modelos": {
            "juridico.atendimento": EDICAO,
            "juridico.advogado": EDICAO,
            "financeiro.comissaoparceiro": TOTAL,
            "juridico.honorario": EDICAO,
            "juridico.documentoassinatura": EDICAO,
            "crm.anexocliente": EDICAO,
        },
    },
    ASSISTENTE_JURIDICO_GROUP: {
        "apps": {"juridico": EDICAO, "crm": EDICAO},
        "modelos": {
            "financeiro.contareceber": LEITURA,
            "financeiro.comissaoparceiro": (),
            "juridico.integracaotribunal": LEITURA,
        },
    },
    ADVOGADO_ASSOCIADO_GROUP: {
        "apps": {"juridico": EDICAO, "crm": LEITURA},
        "modelos": {
            "crm.conta": EDICAO,
            "financeiro.comissaoparceiro": LEITURA,
            "juridico.integracaotribunal": (),
            "crm.anexocliente": EDICAO,
        },
    },
}


def _permissoes_do_perfil(perfil):
    filtro = Q(pk__in=[])
    excecoes = perfil.get("modelos", {})
    for app, acoes in perfil["apps"].items():
        for acao in acoes:
            filtro |= Q(content_type__app_label=app, codename__startswith=f"{acao}_")
    for chave in excecoes:
        app, modelo = chave.split(".")
        filtro &= ~Q(content_type__app_label=app, content_type__model=modelo)
    for chave, acoes in excecoes.items():
        app, modelo = chave.split(".")
        for acao in acoes:
            filtro |= Q(content_type__app_label=app, content_type__model=modelo, codename=f"{acao}_{modelo}")
    return Permission.objects.filter(filtro)


def setup_access_groups():
    groups = {}
    for name in (ADMIN_GROUP, MANAGER_GROUP, OPERATOR_GROUP, *PERFIS):
        groups[name], _ = Group.objects.get_or_create(name=name)
    for name, perfil in PERFIS.items():
        groups[name].permissions.set(_permissoes_do_perfil(perfil))

    all_permissions = Permission.objects.all()
    groups[ADMIN_GROUP].permissions.set(all_permissions)
    groups[MANAGER_GROUP].permissions.set(all_permissions)
    groups[OPERATOR_GROUP].permissions.set(
        all_permissions.filter(
            Q(
                content_type__app_label__in=BUSINESS_APP_LABELS,
                codename__startswith="view_",
            )
            | Q(
                content_type__app_label="pdv",
                codename__in=OPERATOR_PDV_PERMISSIONS,
            )
        )
    )
    return groups
