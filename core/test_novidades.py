"""Testes dos recursos: consultas salvas do DJEN, parceiros, comissões, anexos, agenda, kanban, perfis e chamados."""

import json
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.access_control import (
    ADVOGADO_ASSOCIADO_GROUP,
    ASSISTENTE_JURIDICO_GROUP,
    DIRETOR_COMERCIAL_GROUP,
    MANAGER_GROUP,
    OPERATOR_GROUP,
    RECEPCIONISTA_GROUP,
    setup_access_groups,
)
from core.models import ArtigoAjuda, ChamadoSuporte
from core.support import buscar_artigos
from crm.models import AnexoCliente, Conta, Proposta
from financeiro.models import ComissaoParceiro, ContaPagar, ContaReceber, PedidoVenda
from juridico import djen
from juridico.models import (
    Advogado,
    Audiencia,
    ColunaKanban,
    Prazo,
    Processo,
    ProcessoEncontrado,
    PublicacaoDJEN,
    Tarefa,
)

CNJ = "5009876-11.2026.4.02.5101"


class Resposta:
    def __init__(self, dados):
        self._corpo = json.dumps(dados).encode()
        self.headers = {"x-ratelimit-remaining": "18"}

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def publicacao(djen_id, advogados, data="2026-11-10", texto="Intime-se a parte autora."):
    return {
        "id": djen_id,
        "numero_processo": CNJ.replace("-", "").replace(".", ""),
        "siglaTribunal": "TRF2",
        "nomeOrgao": "1ª Vara Federal",
        "nomeClasse": "Procedimento Comum",
        "tipoComunicacao": "Intimação",
        "texto": texto,
        "data_disponibilizacao": data,
        "link": "https://comunica.pje.jus.br/consulta/abc",
        "destinatarios": [{"nome": "Maria", "polo": "A"}],
        "destinatarioadvogados": [
            {"advogado": {"nome": nome, "numero_oab": oab, "uf_oab": uf}} for nome, oab, uf in advogados
        ],
    }


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.groups = setup_access_groups()
        users = get_user_model().objects
        cls.manager = users.create_user("gerente", password="x", email="g@example.com")
        cls.manager.groups.add(cls.groups[MANAGER_GROUP])
        cls.operator = users.create_user("operador", password="x")
        cls.operator.groups.add(cls.groups[OPERATOR_GROUP])
        cls.admin = users.create_superuser("admin-suporte", "admin@example.com", "x")
        cls.cliente = Conta.objects.create(nome="Cliente Teste", documento="11122233344")


class DJENConsultaTests(Base):
    def setUp(self):
        self.katia = Advogado.objects.create(nome="Katia", oab_numero="111", oab_uf="RJ")
        self.parceiro = Advogado.objects.create(nome="Dr. Parceiro", oab_numero="222", oab_uf="RJ", tipo="parceiro")

    def _buscar(self, itens):
        with mock.patch.object(djen, "urlopen", lambda req, timeout: Resposta({"count": len(itens), "items": itens})):
            return djen.sincronizar_advogado(self.katia, dias=30, espera=lambda s: None)

    def test_salva_publicacoes_e_outros_advogados(self):
        resumo = self._buscar([
            publicacao("1", [("Katia", "111", "RJ"), ("Dr. Parceiro", "222", "RJ"), ("Dra. Outra", "333", "SP")]),
            publicacao("2", [("Katia", "111", "RJ")], data="2026-11-12", texto="Sentença publicada."),
        ])
        self.assertEqual(resumo["parceiros"], 1)
        encontrado = ProcessoEncontrado.objects.get(numero_cnj=CNJ)
        self.assertEqual(PublicacaoDJEN.objects.filter(encontrado=encontrado).count(), 2)
        self.assertEqual({o["oab_numero"] for o in encontrado.outros_advogados}, {"222", "333"})
        self.assertIn(self.parceiro, encontrado.advogados.all())

        # Rodar de novo não duplica as publicações.
        self._buscar([publicacao("1", [("Katia", "111", "RJ")])])
        self.assertEqual(PublicacaoDJEN.objects.count(), 2)

        self.client.force_login(self.manager)
        pagina = self.client.get(reverse("encontrado-consulta", args=[encontrado.pk]))
        self.assertContains(pagina, "Sentença publicada.")
        self.assertContains(pagina, "Cadastrar como parceiro")  # Dra. Outra ainda não cadastrada
        self.assertContains(pagina, "Dr. Parceiro")
        ficha = self.client.get(reverse("advogado-detalhe", args=[self.katia.pk]), follow=True)
        self.assertContains(ficha, reverse("encontrado-consulta", args=[encontrado.pk]))
        lista = self.client.get(reverse("djen-consultas") + "?q=TRF2", follow=True)  # agora em Processos
        self.assertContains(lista, CNJ)

    def test_parceiro_vinculado_ao_processo_existente(self):
        processo = Processo.objects.create(
            numero_cnj=CNJ, titulo="Ação", cliente=self.cliente, tribunal="TRF2", responsavel=self.manager
        )
        self._buscar([publicacao("9", [("Katia", "111", "RJ"), ("Dr. Parceiro", "222", "RJ")])])
        self.assertEqual(set(processo.advogados.all()), {self.katia, self.parceiro})

    def test_operador_pode_ver_mas_consulta_exige_login(self):
        encontrado = ProcessoEncontrado.objects.create(numero_cnj=CNJ)
        url = reverse("encontrado-consulta", args=[encontrado.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.operator)
        self.assertEqual(self.client.get(url).status_code, 200)


class ComissaoTests(Base):
    def setUp(self):
        proposta = Proposta.objects.create(conta=self.cliente, valor_total=Decimal("3000"), status=Proposta.Status.RASCUNHO, data_validade=date(2026, 12, 31))
        self.pedido = PedidoVenda.objects.create(proposta=proposta, valor_final=Decimal("3000"), data_faturamento=date(2026, 11, 1))
        self.parceiro = Advogado.objects.create(
            nome="Luan", oab_numero="555", oab_uf="RJ", tipo="associado", chave_pix="luan@pix", banco="260 - Nubank"
        )
        self.entrada = ContaReceber.objects.create(
            conta=self.cliente, pedido_venda=self.pedido, valor_parcela=Decimal("1000"), data_vencimento=date(2026, 11, 5)
        )
        self.parcela = ContaReceber.objects.create(
            conta=self.cliente, pedido_venda=self.pedido, valor_parcela=Decimal("1000"), data_vencimento=date(2026, 12, 5)
        )

    def _pagar(self, conta, status=ContaReceber.StatusPagamento.PAGO):
        conta.status_pagamento = status
        conta.save()

    def test_entrada_e_parcelas(self):
        ComissaoParceiro.objects.create(pedido_venda=self.pedido, parceiro=self.parceiro, percentual=Decimal("10"))
        self._pagar(self.entrada)
        self._pagar(self.parcela)
        self._pagar(self.parcela)  # salvar de novo não duplica
        contas = ContaPagar.objects.filter(comissao__isnull=False)
        self.assertEqual(contas.count(), 2)
        conta = contas.first()
        self.assertEqual(conta.valor, Decimal("100.00"))
        self.assertEqual(conta.categoria, ContaPagar.Categoria.PARCEIROS)
        self.assertEqual(conta.forma_pagamento, ContaPagar.FormaPagamento.PIX)
        self.assertEqual(conta.codigo_barras, "luan@pix")

    def test_so_entrada(self):
        ComissaoParceiro.objects.create(
            pedido_venda=self.pedido, parceiro=self.parceiro, percentual=Decimal("12.5"), base=ComissaoParceiro.Base.ENTRADA
        )
        self._pagar(self.parcela)
        self.assertFalse(ContaPagar.objects.exists())
        self._pagar(self.entrada)
        self.assertEqual(ContaPagar.objects.get().valor, Decimal("125.00"))

    def test_a_partir_da_primeira_parcela(self):
        ComissaoParceiro.objects.create(
            pedido_venda=self.pedido, parceiro=self.parceiro, percentual=Decimal("5"), base=ComissaoParceiro.Base.PARCELAS
        )
        self._pagar(self.entrada)
        self.assertFalse(ContaPagar.objects.exists())
        self._pagar(self.parcela)
        self.assertEqual(ContaPagar.objects.get().conta_receber_origem, self.parcela)

    def test_estorno_cancela_e_repagar_reativa(self):
        ComissaoParceiro.objects.create(pedido_venda=self.pedido, parceiro=self.parceiro, percentual=Decimal("10"))
        self._pagar(self.entrada)
        self._pagar(self.entrada, ContaReceber.StatusPagamento.PENDENTE)
        self.assertEqual(ContaPagar.objects.get().status, ContaPagar.Status.CANCELADO)
        self._pagar(self.entrada)
        self.assertEqual(ContaPagar.objects.get().status, ContaPagar.Status.A_PAGAR)

    def test_tela_de_comissoes(self):
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse("record-create", args=["comissoes"]),
            {"pedido_venda": self.pedido.pk, "parceiro": self.parceiro.pk, "percentual": "10", "base": "entrada_parcelas",
             "dias_para_pagar": "5", "ativa": "on"},
        )
        self.assertRedirects(response, reverse("record-list", args=["comissoes"]), fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse("record-list", args=["comissoes"])), "Luan")
        invalido = self.client.post(
            reverse("record-create", args=["comissoes"]),
            {"pedido_venda": self.pedido.pk, "parceiro": self.parceiro.pk, "percentual": "150", "base": "entrada"},
        )
        self.assertEqual(invalido.status_code, 200)


class AnexoTests(Base):
    def test_enviar_baixar_excluir(self):
        self.client.force_login(self.manager)
        url = reverse("cliente-anexo-enviar", args=[self.cliente.pk])
        arquivo = SimpleUploadedFile("rg.pdf", b"%PDF-1.4 teste", content_type="application/pdf")
        response = self.client.post(url, {"arquivos": [arquivo], "descricao": "RG"})
        self.assertRedirects(
            response, reverse("cliente-documentos", args=[self.cliente.pk]) + "#anexos", fetch_redirect_response=False
        )
        anexo = AnexoCliente.objects.get()
        self.assertEqual((anexo.descricao, anexo.tamanho, anexo.content_type), ("RG", 14, "application/pdf"))
        pagina = self.client.get(reverse("cliente-documentos", args=[self.cliente.pk]))
        self.assertContains(pagina, "Anexos")
        self.assertContains(pagina, "rg.pdf")
        baixar = self.client.get(reverse("cliente-anexo-baixar", args=[self.cliente.pk, anexo.pk]))
        self.assertEqual(baixar.content, b"%PDF-1.4 teste")
        self.assertTrue(baixar["Content-Disposition"].startswith("attachment"))
        ver = self.client.get(reverse("cliente-anexo-baixar", args=[self.cliente.pk, anexo.pk]) + "?ver=1")
        self.assertTrue(ver["Content-Disposition"].startswith("inline"))
        self.client.post(reverse("cliente-anexo-excluir", args=[self.cliente.pk, anexo.pk]))
        self.assertFalse(AnexoCliente.objects.exists())

    def test_bloqueia_html_e_operador(self):
        self.client.force_login(self.manager)
        url = reverse("cliente-anexo-enviar", args=[self.cliente.pk])
        self.client.post(url, {"arquivos": [SimpleUploadedFile("x.html", b"<script>")]})
        self.assertFalse(AnexoCliente.objects.exists())
        self.client.force_login(self.operator)
        self.assertEqual(self.client.post(url, {"arquivos": [SimpleUploadedFile("a.pdf", b"1")]}).status_code, 403)


class AgendaTests(Base):
    def test_visoes(self):
        hoje = timezone.localdate()
        processo = Processo.objects.create(
            numero_cnj="0001111-22.2026.8.19.0001", titulo="P", cliente=self.cliente, tribunal="TJRJ", responsavel=self.manager
        )
        Prazo.objects.create(processo=processo, titulo="Contestação", responsavel=self.manager, data_vencimento=hoje)
        Tarefa.objects.create(titulo="Ligar para cliente", responsavel=self.operator, vencimento=hoje)
        Audiencia.objects.create(
            processo=processo, titulo="Audiência de conciliação", responsavel=self.manager,
            data_hora=timezone.make_aware(timezone.datetime.combine(hoje, timezone.datetime.min.time()).replace(hour=14)),
        )
        self.client.force_login(self.manager)
        for visao in ("dia", "semana", "mes"):
            response = self.client.get(reverse("agenda") + f"?visao={visao}&data={hoje:%Y-%m-%d}")
            self.assertContains(response, "Contestação")
            self.assertContains(response, "Audiência de conciliação")
            self.assertContains(response, "Ligar para cliente")
        meus = self.client.get(reverse("agenda") + "?meus=1")
        self.assertNotContains(meus, "Ligar para cliente")
        so_prazos = self.client.get(reverse("agenda") + "?tipo=prazos")
        self.assertNotContains(so_prazos, "Audiência de conciliação")
        self.assertEqual(self.client.get(reverse("agenda") + "?data=lixo").status_code, 200)


class KanbanTests(Base):
    def test_colunas_personalizadas(self):
        self.assertEqual(ColunaKanban.objects.count(), 4)  # layout padrão criado pela migration
        aguardando = ColunaKanban.objects.get(nome__startswith="Aguardando")
        tarefa = Tarefa.objects.create(titulo="Cobrar documentos", responsavel=self.manager)
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse("kanban-mover", args=[tarefa.pk]), {"coluna": aguardando.pk}, HTTP_X_REQUESTED_WITH="fetch"
        )
        self.assertEqual(response.json()["coluna"], aguardando.pk)
        tarefa.refresh_from_db()
        self.assertEqual((tarefa.status, tarefa.coluna), (Tarefa.Status.EM_ANDAMENTO, aguardando))
        board = self.client.get(reverse("kanban"))
        self.assertContains(board, "Aguardando cliente/tribunal")
        self.assertContains(board, "Personalizar colunas")

        ColunaKanban.objects.create(nome="Revisão", status="em_andamento", cor="#ff0000", ordem=9)
        self.assertContains(self.client.get(reverse("kanban")), "Revisão")
        self.client.post(reverse("kanban-layout-padrao"))
        self.assertFalse(ColunaKanban.objects.filter(nome="Revisão").exists())
        tarefa.refresh_from_db()
        self.assertIsNone(tarefa.coluna)
        self.assertEqual(self.client.post(reverse("kanban-mover", args=[tarefa.pk]), {"coluna": "999999"}).status_code, 400)


class PerfisTests(Base):
    def _user(self, grupo):
        user = get_user_model().objects.create_user(grupo.replace(" ", "-"), password="x")
        user.groups.add(Group.objects.get(name=grupo))
        return get_user_model().objects.get(pk=user.pk)

    def test_permissoes_dos_perfis(self):
        recepcao = self._user(RECEPCIONISTA_GROUP)
        self.assertTrue(recepcao.has_perm("crm.add_conta"))
        self.assertTrue(recepcao.has_perm("juridico.add_audiencia"))
        self.assertTrue(recepcao.has_perm("juridico.view_processo"))
        self.assertFalse(recepcao.has_perm("juridico.change_processo"))
        self.assertFalse(recepcao.has_perm("juridico.view_honorario"))
        self.assertFalse(recepcao.has_perm("financeiro.view_contareceber"))

        diretor = self._user(DIRETOR_COMERCIAL_GROUP)
        self.assertTrue(diretor.has_perm("financeiro.delete_contareceber"))
        self.assertTrue(diretor.has_perm("financeiro.add_comissaoparceiro"))
        self.assertFalse(diretor.has_perm("juridico.change_processo"))

        assistente = self._user(ASSISTENTE_JURIDICO_GROUP)
        self.assertTrue(assistente.has_perm("juridico.change_processo"))
        self.assertFalse(assistente.has_perm("juridico.delete_processo"))
        self.assertTrue(assistente.has_perm("financeiro.view_contareceber"))
        self.assertFalse(assistente.has_perm("financeiro.view_comissaoparceiro"))

        associado = self._user(ADVOGADO_ASSOCIADO_GROUP)
        self.assertTrue(associado.has_perm("juridico.add_peca" "juridica"))
        self.assertTrue(associado.has_perm("financeiro.view_comissaoparceiro"))
        self.assertFalse(associado.has_perm("financeiro.change_comissaoparceiro"))
        self.assertFalse(associado.has_perm("financeiro.view_contapagar"))


class SuporteHumanoTests(Base):
    def test_abrir_responder_resolver(self):
        self.client.force_login(self.operator)
        response = self.client.post(
            reverse("ajuda-chamado-abrir"),
            {"assunto": "Não consigo gerar boleto", "descricao": "Aparece erro", "conversa": "Eu: ...", "pagina": "Contas"},
            HTTP_X_REQUESTED_WITH="fetch",
        )
        dados = response.json()
        chamado = ChamadoSuporte.objects.get(pk=dados["numero"])
        self.assertTrue(dados["avisados"])  # e-mail para o superusuário (backend de teste)
        self.assertEqual(chamado.usuario, self.operator)
        self.assertContains(self.client.get(reverse("ajuda-chamados")), "Não consigo gerar boleto")

        outro = get_user_model().objects.create_user("curioso", password="x")
        self.client.force_login(outro)
        self.assertEqual(self.client.get(reverse("ajuda-chamado", args=[chamado.pk])).status_code, 404)

        self.client.force_login(self.admin)
        self.client.post(reverse("ajuda-chamado", args=[chamado.pk]), {"resposta": "Configure o banco.", "status": "em_atendimento"})
        chamado.refresh_from_db()
        self.assertEqual((chamado.resposta, chamado.respondido_por, chamado.status), ("Configure o banco.", self.admin, "em_atendimento"))

        self.client.force_login(self.operator)
        self.assertContains(self.client.get(reverse("ajuda-chamado", args=[chamado.pk])), "Configure o banco.")
        self.client.post(reverse("ajuda-chamado", args=[chamado.pk]), {"acao": "resolvido", "resposta": "hack"})
        chamado.refresh_from_db()
        self.assertEqual((chamado.status, chamado.resposta), ("resolvido", "Configure o banco."))

    def test_base_de_conhecimento_do_escritorio(self):
        ArtigoAjuda.objects.create(titulo="Como emitir boleto no banco", texto="Use o internet banking.", palavras="boleto")
        ArtigoAjuda.objects.create(titulo="Rascunho escondido", texto="x", palavras="boleto", ativo=False)
        titulos = [a.titulo for a in buscar_artigos("boleto", self.operator)]
        self.assertIn("Como emitir boleto no banco", titulos)
        self.assertNotIn("Rascunho escondido", titulos)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("record-list", args=["base-conhecimento"])).status_code, 200)


class HomeMesTests(Base):
    def test_card_a_receber_no_mes(self):
        proposta = Proposta.objects.create(conta=self.cliente, valor_total=Decimal("1"), status=Proposta.Status.RASCUNHO, data_validade=date(2026, 12, 31))
        pedido = PedidoVenda.objects.create(proposta=proposta, valor_final=Decimal("1"), data_faturamento=timezone.localdate())
        hoje = timezone.localdate()
        ContaReceber.objects.create(conta=self.cliente, pedido_venda=pedido, valor_parcela=Decimal("700"), data_vencimento=hoje)
        ContaReceber.objects.create(
            conta=self.cliente, pedido_venda=pedido, valor_parcela=Decimal("50"), data_vencimento=hoje + timedelta(days=40)
        )
        self.client.force_login(self.manager)
        response = self.client.get(reverse("home"))
        card = next(s for s in response.context["stats"] if s["label"] == "A receber no mês")
        self.assertEqual(card["value"], Decimal("700"))
