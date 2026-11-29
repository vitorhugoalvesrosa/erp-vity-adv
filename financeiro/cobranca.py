"""Cobrança bancária: emissão de boleto/Pix/cartão e baixa automática das parcelas, em qualquer banco.

Os bancos ficam em financeiro/bancos/ (Asaas, Banco Inter, Mercado Pago e Efí). Aqui fica a regra
igual para todos: escolher a conta, criar a cobrança e dar baixa na parcela quando o banco avisar.
"""

import logging
import secrets
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core.secure_storage import encrypt_bytes, encrypt_text

from .bancos import PROVEDORES, BancoErro, Situacao, provedor
from .models import Cobranca, ConfiguracaoCobranca, ContaPagar, ContaReceber, Pagamento, TaxaCartao

logger = logging.getLogger(__name__)
CobrancaErro = BancoErro


# --- Contas configuradas -----------------------------------------------------------------


def contas_utilizaveis():
    return [c for c in ConfiguracaoCobranca.objects.all() if c.utilizavel]


def configuracao():
    """Conta padrão (ou a primeira utilizável)."""
    contas = contas_utilizaveis()
    return next((c for c in contas if c.padrao), contas[0] if contas else None)


def configuracao_ativa(config_id=None):
    if config_id:
        config = ConfiguracaoCobranca.objects.filter(pk=config_id).first()
        if not config or not config.utilizavel:
            raise CobrancaErro("A conta bancária escolhida não está ativa ou está sem credenciais.")
        return config
    config = configuracao()
    if not config:
        raise CobrancaErro(
            "Nenhuma conta bancária configurada. Peça ao administrador para conectar uma em "
            "Administração → Integrações e APIs → Banco e cobranças."
        )
    return config


def salvar_chave(config, api_key):
    config.api_key_encrypted = encrypt_text(api_key)
    config.api_key_hint = api_key[-4:]
    garantir_webhook_token(config, salvar=False)


def salvar_segredos(config, *, client_secret=None, certificado=None, chave_privada=None):
    if client_secret:
        config.client_secret_encrypted = encrypt_text(client_secret)
        config.api_key_hint = client_secret[-4:]
    if certificado:
        config.certificado_encrypted = encrypt_bytes(certificado)
        config.certificado_info = _resumo_certificado(certificado)
    if chave_privada:
        config.chave_privada_encrypted = encrypt_bytes(chave_privada)
    garantir_webhook_token(config, salvar=False)


def _resumo_certificado(conteudo):
    from cryptography import x509

    try:
        cert = x509.load_pem_x509_certificate(conteudo)
    except ValueError:
        return "Certificado enviado"
    return f"Certificado válido até {cert.not_valid_after_utc:%d/%m/%Y}"[:255]


def garantir_webhook_token(config, salvar=True):
    if not config.webhook_token:
        config.webhook_token = secrets.token_urlsafe(32)
        if salvar and config.pk:
            config.save(update_fields=["webhook_token"])
    return config.webhook_token


def testar_conexao(config):
    try:
        mensagem = provedor(config).testar()
        ok = True
    except BancoErro as exc:
        ok, mensagem = False, str(exc)
    config.ultimo_teste_em = timezone.now()
    config.ultimo_teste_ok = ok
    config.ultimo_teste_mensagem = mensagem[:500]
    config.save(update_fields=["ultimo_teste_em", "ultimo_teste_ok", "ultimo_teste_mensagem"])
    return ok, mensagem


# --- Taxas do cartão ---------------------------------------------------------------------


def taxa_cartao(parcelas):
    return TaxaCartao.objects.filter(parcelas=parcelas).first()


def simular_cartao(valor):
    valor = Decimal(valor)
    linhas = []
    for taxa in TaxaCartao.objects.all():
        com_repasse = taxa.valor_com_repasse(valor)
        linhas.append({
            "parcelas": taxa.parcelas, "percentual": taxa.percentual,
            "parcela": (valor / taxa.parcelas).quantize(Decimal("0.01")), "recebe": taxa.liquido(valor),
            "com_repasse": com_repasse, "parcela_com_repasse": (com_repasse / taxa.parcelas).quantize(Decimal("0.01")),
        })
    return linhas


def valor_para_cobrar(conta_receber, forma, parcelas=1, repassar_taxa=False):
    valor = conta_receber.valor_parcela
    taxa = taxa_cartao(parcelas) if forma == Cobranca.Forma.CARTAO else None
    if forma == Cobranca.Forma.CARTAO and parcelas > 1 and taxa is None:
        raise CobrancaErro(f"Não há taxa cadastrada para {parcelas}x no cartão.")
    if taxa and repassar_taxa:
        valor = taxa.valor_com_repasse(valor)
    return valor, taxa


# --- Emissão -----------------------------------------------------------------------------


def emitir(conta_receber, forma, *, parcelas=1, repassar_taxa=False, usuario=None, config_id=None, webhook_url=""):
    """Cria a cobrança no banco escolhido e devolve o registro `Cobranca`."""
    config = configuracao_ativa(config_id)
    banco = provedor(config)
    if forma not in banco.formas:
        raise CobrancaErro(f"O {banco.nome} não emite cobrança por {Cobranca.Forma(forma).label.lower()}. Escolha outra conta ou forma.")
    if conta_receber.status_pagamento == ContaReceber.StatusPagamento.PAGO:
        raise CobrancaErro("Esta parcela já está paga.")
    if conta_receber.cobrancas.filter(status__in=[Cobranca.Status.PENDENTE, Cobranca.Status.VENCIDA]).exists():
        raise CobrancaErro("Já existe uma cobrança em aberto para esta parcela. Cancele-a antes de gerar outra.")
    parcelas = parcelas if forma == Cobranca.Forma.CARTAO else 1
    if parcelas > banco.max_parcelas:
        raise CobrancaErro(f"O {banco.nome} aceita no máximo {banco.max_parcelas}x.")
    valor, taxa = valor_para_cobrar(conta_receber, forma, parcelas, repassar_taxa)
    hoje = timezone.localdate()
    vencimento = conta_receber.data_vencimento
    if vencimento < hoje:
        vencimento = hoje + timezone.timedelta(days=config.dias_vencimento_padrao)

    cobranca = Cobranca.objects.create(
        conta_receber=conta_receber, configuracao=config, provedor=config.provedor, forma=forma, parcelas_cartao=parcelas,
        valor=valor, taxa_repassada=bool(taxa and repassar_taxa), taxa_percentual=taxa.percentual if taxa else None,
        vencimento=vencimento, criado_por=usuario,
    )
    try:
        emissao = banco.emitir(cobranca, webhook_url=webhook_url)
    except BancoErro as exc:
        cobranca.status = Cobranca.Status.ERRO
        cobranca.mensagem = str(exc)[:500]
        cobranca.save(update_fields=["status", "mensagem", "atualizado_em"])
        raise
    for campo, valor_campo in emissao.__dict__.items():
        setattr(cobranca, campo, valor_campo)
    cobranca.mensagem = f"Emitida no {banco.nome}."
    cobranca.save()
    return cobranca


# --- Baixa automática --------------------------------------------------------------------


@transaction.atomic
def aplicar_status(cobranca, situacao: Situacao):
    """Atualiza a cobrança e a parcela conforme a situação no banco. Idempotente."""
    cobranca = Cobranca.objects.select_for_update().select_related("conta_receber__conta").get(pk=cobranca.pk)
    for campo, valor in (situacao.emissao or {}).items():
        if valor and not getattr(cobranca, campo):
            setattr(cobranca, campo, valor)
    parcela = cobranca.conta_receber
    novo = situacao.status if situacao.status in Cobranca.Status.values else cobranca.status
    banco = PROVEDORES.get(cobranca.provedor)
    nome_banco = banco.nome if banco else "banco"

    if novo == Cobranca.Status.PAGA and cobranca.status != Cobranca.Status.PAGA:
        pago_em = situacao.pago_em or timezone.localdate()
        valor_pago = situacao.valor_pago or cobranca.valor
        cobranca.pago_em, cobranca.valor_pago = pago_em, valor_pago
        cobranca.valor_liquido = situacao.valor_liquido
        cobranca.pagamento = Pagamento.objects.create(
            conta_receber=parcela, valor=valor_pago, data_pagamento=pago_em,
            metodo_pagamento=situacao.metodo if situacao.metodo in Pagamento.MetodoPagamento.values else Pagamento.MetodoPagamento.TRANSFERENCIA,
        )
        if cobranca.valor_liquido is not None and cobranca.valor_liquido < valor_pago:
            ContaPagar.objects.create(
                descricao=f"Tarifa da cobrança #{cobranca.pk} — {parcela.conta.nome}"[:255],
                favorecido=nome_banco, categoria=ContaPagar.Categoria.TARIFAS, valor=valor_pago - cobranca.valor_liquido,
                data_vencimento=pago_em, status=ContaPagar.Status.PAGO, data_pagamento=pago_em,
                forma_pagamento=ContaPagar.FormaPagamento.DEBITO_AUTOMATICO, cliente=parcela.conta,
                observacoes="Lançada automaticamente: descontada pelo banco no recebimento.",
            )
        parcela.status_pagamento = ContaReceber.StatusPagamento.PAGO
        parcela.save()  # dispara as comissões dos parceiros
        cobranca.mensagem = f"Pagamento confirmado pelo {nome_banco} em {pago_em:%d/%m/%Y}."
    elif novo in (Cobranca.Status.ESTORNADA, Cobranca.Status.CANCELADA) and cobranca.status == Cobranca.Status.PAGA:
        if cobranca.pagamento_id:
            Pagamento.objects.filter(pk=cobranca.pagamento_id).delete()
            cobranca.pagamento = None
        parcela.status_pagamento = (
            ContaReceber.StatusPagamento.ATRASADO if parcela.data_vencimento < timezone.localdate()
            else ContaReceber.StatusPagamento.PENDENTE
        )
        parcela.save()
        cobranca.mensagem = "Pagamento estornado no banco: a parcela voltou para em aberto."
    elif novo == Cobranca.Status.VENCIDA and parcela.status_pagamento == ContaReceber.StatusPagamento.PENDENTE:
        parcela.status_pagamento = ContaReceber.StatusPagamento.ATRASADO
        parcela.save()
    if cobranca.status == Cobranca.Status.PAGA and novo == Cobranca.Status.PENDENTE:
        novo = Cobranca.Status.PAGA  # parcelas do cartão chegam depois; a cobrança já está paga
    cobranca.status = novo
    cobranca.save()
    return cobranca


def _banco_da(cobranca):
    config = cobranca.configuracao
    if not config or not config.tem_chave:
        raise CobrancaErro("A conta bancária desta cobrança foi removida ou está sem credenciais.")
    return provedor(config)


def atualizar(cobranca):
    if not cobranca.id_externo:
        raise CobrancaErro("Esta cobrança não chegou a ser criada no banco.")
    return aplicar_status(cobranca, _banco_da(cobranca).consultar(cobranca))


def cancelar(cobranca):
    if cobranca.status == Cobranca.Status.PAGA:
        raise CobrancaErro("Cobrança paga não pode ser cancelada; faça o estorno no banco.")
    if cobranca.id_externo:
        _banco_da(cobranca).cancelar(cobranca)
    cobranca.status = Cobranca.Status.CANCELADA
    cobranca.mensagem = "Cancelada pelo ERP."
    cobranca.save(update_fields=["status", "mensagem", "atualizado_em"])
    return cobranca


def pdf_boleto(cobranca):
    return _banco_da(cobranca).pdf(cobranca)


def localizar_cobranca(config):
    """Função usada pelos provedores no webhook: acha a cobrança pelo ID no banco ou pela referência."""

    def localizar(id_externo="", referencia=""):
        qs = Cobranca.objects.filter(configuracao=config)
        if id_externo:
            cobranca = qs.filter(id_externo__in=[id_externo, f"pref:{id_externo}"]).first()
            if cobranca:
                return cobranca
        if referencia.startswith("erp-cr-") and "-cob-" in referencia:
            pk = referencia.rsplit("-cob-", 1)[1]
            if pk.isdigit():
                return qs.filter(pk=int(pk)).first()
        return None

    return localizar


def processar_webhook(config, request):
    resultados = provedor(config).webhook(request, localizar_cobranca(config))
    atualizadas = []
    for cobranca, situacao in resultados:
        if situacao is None:
            atualizadas.append(atualizar(cobranca))
        else:
            atualizadas.append(aplicar_status(cobranca, situacao))
    return atualizadas


def sincronizar_abertas(limite=200):
    """Rotina de segurança: consulta no banco as cobranças em aberto (caso algum aviso se perca)."""
    resultado = {"verificadas": 0, "pagas": 0, "erros": 0}
    abertas = Cobranca.objects.filter(status__in=[Cobranca.Status.PENDENTE, Cobranca.Status.VENCIDA]).exclude(id_externo="")
    for cobranca in abertas.select_related("configuracao")[:limite]:
        resultado["verificadas"] += 1
        try:
            if atualizar(cobranca).status == Cobranca.Status.PAGA:
                resultado["pagas"] += 1
        except CobrancaErro:
            resultado["erros"] += 1
    return resultado
