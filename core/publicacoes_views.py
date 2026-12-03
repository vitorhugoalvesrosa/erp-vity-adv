"""Providências a partir de uma publicação: nova tarefa ou novo prazo ligados ao processo."""

from datetime import timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from juridico.models import Publicacao, Tarefa

from .forms import PrazoForm, TarefaForm

TIPOS = {
    "tarefa": {"form": TarefaForm, "permissao": "juridico.add_tarefa", "rotulo": "tarefa"},
    "prazo": {"form": PrazoForm, "permissao": "juridico.add_prazo", "rotulo": "prazo"},
}


class _MarcarTratada(forms.Form):
    marcar_tratada = forms.BooleanField(
        label="Marcar a publicação como tratada",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-checkbox"}),
    )


def _texto_origem(publicacao):
    cabecalho = (
        f"Publicação de {publicacao.publicada_em:%d/%m/%Y} ({publicacao.tribunal}): {publicacao.titulo}"
    )
    corpo = publicacao.resumo_ia or publicacao.conteudo
    if len(corpo) > 1500:
        corpo = corpo[:1500].rsplit(" ", 1)[0] + "…"
    return f"{cabecalho}\n\n{corpo}"


def _iniciais(publicacao, tipo, usuario):
    processo = publicacao.processo
    titulo = publicacao.providencia_ia or f"Tratar publicação: {publicacao.titulo}"
    vencimento = None
    if publicacao.prazo_ia_dias:
        vencimento = publicacao.publicada_em + timedelta(days=publicacao.prazo_ia_dias)
    iniciais = {
        "processo": processo.pk if processo else None,
        "titulo": titulo[:255],
        "responsavel": processo.responsavel_id if processo else usuario.pk,
    }
    if tipo == "tarefa":
        urgente = publicacao.urgente or publicacao.urgente_ia
        iniciais.update(
            {
                "descricao": _texto_origem(publicacao),
                "prioridade": Tarefa.Prioridade.URGENTE if urgente else Tarefa.Prioridade.ALTA,
                "vencimento": vencimento,
            }
        )
    else:
        iniciais.update({"observacoes": _texto_origem(publicacao), "data_vencimento": vencimento})
    return iniciais


@login_required
def publicacao_providencia(request, pk):
    if not request.user.has_perm("juridico.view_publicacao"):
        raise PermissionDenied
    publicacao = get_object_or_404(Publicacao.objects.select_related("processo"), pk=pk)
    tipo = request.GET.get("tipo", "tarefa")
    if tipo not in TIPOS:
        tipo = "tarefa"
    config = TIPOS[tipo]
    if not request.user.has_perm(config["permissao"]):
        raise PermissionDenied
    pode_tratar = request.user.has_perm("juridico.change_publicacao")

    dados = request.POST if request.method == "POST" else None
    form = config["form"](dados, initial=None if dados else _iniciais(publicacao, tipo, request.user))
    extra = _MarcarTratada(
        dados,
        initial={"marcar_tratada": not (publicacao.processada or publicacao.descartada)},
        prefix="pub",
    )
    if not pode_tratar:
        extra.fields.pop("marcar_tratada")
    if tipo == "prazo":
        form.fields["processo"].help_text = "Todo prazo precisa de um processo."
    elif not publicacao.processo:
        form.fields["processo"].help_text = "A publicação ainda não tem processo: escolha um para vincular os dois."

    if request.method == "POST" and form.is_valid() and extra.is_valid():
        with transaction.atomic():
            registro = form.save(commit=False)
            registro.publicacao = publicacao
            registro.save()
            form.save_m2m()
            alterados = []
            if not publicacao.processo_id and registro.processo_id:
                publicacao.processo_id = registro.processo_id
                alterados.append("processo")
            if extra.cleaned_data.get("marcar_tratada") and not publicacao.processada:
                publicacao.processada = True
                publicacao.descartada = False
                publicacao.tratada_em = timezone.now()
                alterados += ["processada", "descartada", "tratada_em"]
            if alterados:
                publicacao.save(update_fields=alterados)
        texto = f"{config['rotulo'].capitalize()} “{registro.titulo}” criad{'a' if tipo == 'tarefa' else 'o'}"
        if "processo" in alterados:
            texto += " e publicação vinculada ao processo"
        messages.success(request, texto + ".")
        return redirect("publicacao-ai", pk=publicacao.pk)

    return render(
        request,
        "core/publicacao_providencia.html",
        {
            "page_title": f"Nov{'a' if tipo == 'tarefa' else 'o'} {config['rotulo']} da publicação",
            "active_module": "publicacoes",
            "publicacao": publicacao,
            "tipo": tipo,
            "form": form,
            "extra": extra,
            "pode_tarefa": request.user.has_perm("juridico.add_tarefa"),
            "pode_prazo": request.user.has_perm("juridico.add_prazo"),
        },
    )


def providencias_da_publicacao(publicacao):
    """Tarefas e prazos criados a partir da publicação, para a tela de detalhe."""
    tarefas = list(publicacao.tarefas.select_related("responsavel").order_by("-criada_em"))
    prazos = list(publicacao.prazos.select_related("responsavel").order_by("data_vencimento"))
    for item in tarefas:
        item.tipo = "tarefa"
    for item in prazos:
        item.tipo = "prazo"
    return tarefas + prazos

