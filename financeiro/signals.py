from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import ContaReceber, gerar_comissoes


@receiver(post_save, sender=ContaReceber)
def comissoes_da_parcela(sender, instance, raw=False, **kwargs):
    if raw:
        return
    gerar_comissoes(instance)
