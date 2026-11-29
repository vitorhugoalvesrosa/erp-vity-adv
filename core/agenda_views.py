"""Agenda do escritório: audiências, prazos e tarefas por dia, semana ou mês."""

import calendar
from datetime import date, datetime, time, timedelta

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from juridico.models import Audiencia, Prazo, Tarefa

VISOES = (("dia", "Dia"), ("semana", "Semana"), ("mes", "Mês"))
DIAS_SEMANA = ("Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom")
MESES = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)


def _periodo(visao, referencia):
    if visao == "dia":
        return referencia, referencia
    if visao == "semana":
        inicio = referencia - timedelta(days=referencia.weekday())
        return inicio, inicio + timedelta(days=6)
    primeiro = referencia.replace(day=1)
    ultimo = referencia.replace(day=calendar.monthrange(referencia.year, referencia.month)[1])
    # A grade do mês começa na segunda-feira e termina no domingo.
    return primeiro - timedelta(days=primeiro.weekday()), ultimo + timedelta(days=6 - ultimo.weekday())


def _navegacao(visao, referencia):
    if visao == "dia":
        return referencia - timedelta(days=1), referencia + timedelta(days=1)
    if visao == "semana":
        return referencia - timedelta(days=7), referencia + timedelta(days=7)
    anterior = (referencia.replace(day=1) - timedelta(days=1)).replace(day=1)
    proximo = (referencia.replace(day=28) + timedelta(days=4)).replace(day=1)
    return anterior, proximo


def _titulo(visao, referencia, inicio, fim):
    if visao == "dia":
        return f"{DIAS_SEMANA[referencia.weekday()]}, {referencia:%d/%m/%Y}"
    if visao == "semana":
        return f"{inicio:%d/%m} a {fim:%d/%m/%Y}"
    return f"{MESES[referencia.month - 1].capitalize()} de {referencia.year}"


@login_required
def agenda(request):
    user = request.user
    pode = {
        "audiencias": user.has_perm("juridico.view_audiencia"),
        "prazos": user.has_perm("juridico.view_prazo"),
        "tarefas": user.has_perm("juridico.view_tarefa"),
    }
    if not any(pode.values()):
        raise PermissionDenied
    visao = request.GET.get("visao") if request.GET.get("visao") in dict(VISOES) else "semana"
    hoje = timezone.localdate()
    try:
        referencia = date.fromisoformat(request.GET.get("data", ""))
    except ValueError:
        referencia = hoje
    somente_meus = request.GET.get("meus") == "1"
    tipos = [t for t in request.GET.getlist("tipo") if t in pode] or [t for t, ok in pode.items() if ok]
    inicio, fim = _periodo(visao, referencia)

    eventos = {}

    def add(dia, evento):
        eventos.setdefault(dia, []).append(evento)

    tz = timezone.get_current_timezone()
    if pode["audiencias"] and "audiencias" in tipos:
        qs = Audiencia.objects.select_related("processo", "responsavel").filter(
            data_hora__gte=timezone.make_aware(datetime.combine(inicio, time.min), tz),
            data_hora__lt=timezone.make_aware(datetime.combine(fim + timedelta(days=1), time.min), tz),
        ).exclude(status=Audiencia.Status.CANCELADA)
        if somente_meus:
            qs = qs.filter(responsavel=user)
        for item in qs:
            local = timezone.localtime(item.data_hora)
            add(local.date(), {
                "tipo": "audiencia", "rotulo": "Audiência", "hora": local.strftime("%H:%M"), "titulo": item.titulo,
                "detalhe": item.processo.numero_cnj if item.processo_id else "", "status": item.get_status_display(),
                "url": reverse("record-edit", kwargs={"module": "audiencias", "pk": item.pk}), "ordem": local.time(),
            })
    if pode["prazos"] and "prazos" in tipos:
        qs = Prazo.objects.select_related("processo").filter(data_vencimento__range=(inicio, fim))
        if somente_meus:
            qs = qs.filter(responsavel=user)
        for item in qs:
            add(item.data_vencimento, {
                "tipo": "prazo", "rotulo": "Prazo", "hora": "", "titulo": item.titulo,
                "detalhe": item.processo.numero_cnj if item.processo_id else "", "status": item.get_status_display(),
                "atrasado": item.status == Prazo.Status.ABERTO and item.data_vencimento < hoje,
                "concluido": item.status != Prazo.Status.ABERTO,
                "url": reverse("record-edit", kwargs={"module": "prazos", "pk": item.pk}), "ordem": time.min,
            })
    if pode["tarefas"] and "tarefas" in tipos:
        qs = Tarefa.objects.select_related("processo").filter(vencimento__range=(inicio, fim)).exclude(
            status=Tarefa.Status.CANCELADA
        )
        if somente_meus:
            qs = qs.filter(responsavel=user)
        for item in qs:
            aberta = item.status in (Tarefa.Status.PENDENTE, Tarefa.Status.EM_ANDAMENTO)
            add(item.vencimento, {
                "tipo": "tarefa", "rotulo": "Tarefa", "hora": "", "titulo": item.titulo,
                "detalhe": item.processo.numero_cnj if item.processo_id else "", "status": item.get_status_display(),
                "atrasado": aberta and item.vencimento < hoje, "concluido": not aberta,
                "url": reverse("record-edit", kwargs={"module": "tarefas", "pk": item.pk}), "ordem": time.min,
            })

    dias = []
    atual = inicio
    while atual <= fim:
        lista = sorted(eventos.get(atual, []), key=lambda e: (e["ordem"], e["tipo"], e["titulo"]))
        dias.append({
            "data": atual, "eventos": lista, "hoje": atual == hoje, "fora_do_mes": visao == "mes" and atual.month != referencia.month,
            "nome": DIAS_SEMANA[atual.weekday()],
        })
        atual += timedelta(days=1)
    semanas = [dias[i:i + 7] for i in range(0, len(dias), 7)] if visao == "mes" else []
    anterior, proximo = _navegacao(visao, referencia)
    total = sum(len(d["eventos"]) for d in dias if not d["fora_do_mes"])
    return render(
        request,
        "core/agenda.html",
        {
            "page_title": "Agenda",
            "active_module": "agenda",
            "visao": visao,
            "visoes": VISOES,
            "referencia": referencia,
            "titulo_periodo": _titulo(visao, referencia, inicio, fim),
            "dias": dias,
            "semanas": semanas,
            "dias_semana": DIAS_SEMANA,
            "anterior": anterior,
            "proximo": proximo,
            "hoje": hoje,
            "somente_meus": somente_meus,
            "tipos": tipos,
            "pode": pode,
            "total": total,
            "links_novos": [
                (rotulo, reverse("record-create", kwargs={"module": modulo}))
                for chave, modulo, rotulo, perm in (
                    ("audiencias", "audiencias", "Audiência", "juridico.add_audiencia"),
                    ("prazos", "prazos", "Prazo", "juridico.add_prazo"),
                    ("tarefas", "tarefas", "Tarefa", "juridico.add_tarefa"),
                )
                if user.has_perm(perm)
            ],
        },
    )
