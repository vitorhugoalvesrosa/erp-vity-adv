"""Limpa o teor das publicações já salvas: o DJEN manda HTML com entidades (C&iacute;vel, <section>...)."""

from django.db import migrations


def limpar(apps, schema_editor):
    from juridico.teor import limpar_teor

    PublicacaoDJEN = apps.get_model("juridico", "PublicacaoDJEN")
    for pub in PublicacaoDJEN.objects.only("pk", "texto").iterator(chunk_size=200):
        texto = limpar_teor(pub.texto)
        if texto != pub.texto:
            PublicacaoDJEN.objects.filter(pk=pub.pk).update(texto=texto)

    # Fila de Publicações: só as que vieram do DJEN (as digitadas à mão ficam como estão).
    Publicacao = apps.get_model("juridico", "Publicacao")
    for pub in Publicacao.objects.filter(djen_id__isnull=False).only("pk", "conteudo").iterator(chunk_size=200):
        if "<" not in pub.conteudo and "&" not in pub.conteudo:
            continue
        texto = limpar_teor(pub.conteudo) or pub.conteudo
        if texto != pub.conteudo:
            Publicacao.objects.filter(pk=pub.pk).update(conteudo=texto)


class Migration(migrations.Migration):
    dependencies = [("juridico", "0012_advogado_busca_automatica")]

    operations = [migrations.RunPython(limpar, migrations.RunPython.noop)]
