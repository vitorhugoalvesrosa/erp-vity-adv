from django import template

register = template.Library()


@register.inclusion_tag("core/_exportar.html", takes_context=True)
def botoes_exportar(context, caminho=None):
    """Botões Excel e PDF que repetem a busca e os filtros da tela atual.

    `caminho`: página da lista, quando a tela atual é a resposta de um POST em outra URL.
    """
    request = context["request"]
    params = request.GET.copy() if caminho is None else request.GET.__class__(mutable=True)
    for chave in ("page", "exportar"):
        params.pop(chave, None)
    links = {}
    for formato in ("xlsx", "pdf"):
        params["exportar"] = formato
        links[formato] = f"{caminho or request.path}?{params.urlencode()}"
    return {"links": links}
