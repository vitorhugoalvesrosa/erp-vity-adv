from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.http import require_GET

from .cep import CepIndisponivel, CepInvalido, consultar_cep


@login_required
@require_GET
def cep_consulta(request, cep):
    try:
        endereco = consultar_cep(cep)
    except CepInvalido as exc:
        return JsonResponse({"erro": str(exc)}, status=400)
    except CepIndisponivel:
        return JsonResponse(
            {"erro": "Serviço de CEP indisponível no momento. Preencha o endereço manualmente."},
            status=503,
        )
    if endereco is None:
        return JsonResponse({"erro": "CEP não encontrado na base nacional."}, status=404)
    return JsonResponse(endereco)
