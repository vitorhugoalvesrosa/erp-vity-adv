"""Pesquisa de jurisprudência em todos os tribunais do Brasil.

Não existe uma API pública única de jurisprudência; a tela monta, a partir dos termos, a busca
oficial de cada tribunal (STF, STJ e TST têm busca própria por link) e, para os demais, a busca
restrita ao site do tribunal. Também oferece o JusBrasil, que reúne todos.
"""

from urllib.parse import quote_plus

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render

UFS = ("ac", "al", "ap", "am", "ba", "ce", "df", "es", "go", "ma", "mt", "ms", "mg", "pa", "pb", "pr", "pe", "pi",
       "rj", "rn", "rs", "ro", "rr", "sc", "se", "sp", "to")


def _google(dominio, termos):
    return f"https://www.google.com/search?q={quote_plus(f'{termos} jurisprudência site:{dominio}')}"


def tribunais(termos):
    q = quote_plus(termos)
    grupos = [
        ("Todos os tribunais", [
            ("JusBrasil (todos os tribunais)", f"https://www.jusbrasil.com.br/jurisprudencia/busca?q={q}"),
            ("CJF – Jurisprudência unificada (STF, STJ, TRFs, TNU)", f"https://www.google.com/search?q={quote_plus(termos + ' site:cjf.jus.br OR site:stj.jus.br OR site:stf.jus.br')}"),
        ]),
        ("Tribunais superiores", [
            ("STF", f"https://jurisprudencia.stf.jus.br/pages/search?base=acordaos&queryString={q}"),
            ("STJ", f"https://scon.stj.jus.br/SCON/pesquisar.jsp?livre={q}"),
            ("TST", _google("tst.jus.br", termos)),
            ("TSE", _google("tse.jus.br", termos)),
            ("STM", _google("stm.jus.br", termos)),
        ]),
        ("Tribunais de Justiça (estaduais)", [
            (f"TJ{uf.upper()}" if uf != "df" else "TJDFT", _google("tjdft.jus.br" if uf == "df" else f"tj{uf}.jus.br", termos))
            for uf in UFS
        ]),
        ("Tribunais Regionais Federais", [(f"TRF{n}", _google(f"trf{n}.jus.br", termos)) for n in range(1, 7)]),
        ("Tribunais Regionais do Trabalho", [(f"TRT{n}", _google(f"trt{n}.jus.br", termos)) for n in range(1, 25)]),
    ]
    return grupos


@login_required
def jurisprudencia(request):
    if not request.user.has_perm("juridico.view_processo"):
        raise PermissionDenied
    termos = " ".join((request.GET.get("q") or "").split())[:300]
    return render(
        request,
        "core/jurisprudencia.html",
        {
            "page_title": "Jurisprudência",
            "active_module": "jurisprudencia",
            "termos": termos,
            "grupos": tribunais(termos) if termos else [],
        },
    )
