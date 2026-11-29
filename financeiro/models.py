from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from crm.models import Conta, Proposta


class PedidoVenda(models.Model):
    proposta = models.OneToOneField(
        Proposta,
        on_delete=models.CASCADE,
        related_name="pedido_venda",
    )
    valor_final = models.DecimalField(max_digits=12, decimal_places=2)
    data_faturamento = models.DateField()

    class Meta:
        ordering = ["-data_faturamento"]
        verbose_name = "Pedido de Venda"
        verbose_name_plural = "Pedidos de Venda"

    def __str__(self):
        return f"Pedido {self.pk} - {self.proposta.conta.nome}"


class Contrato(models.Model):
    class Status(models.TextChoices):
        RASCUNHO = "rascunho", "Rascunho"
        AGUARDANDO_ASSINATURA = "aguardando_assinatura", "Aguardando assinatura"
        ATIVO = "ativo", "Ativo"
        CONCLUIDO = "concluido", "Concluído"
        RESCINDIDO = "rescindido", "Rescindido"

    pedido_venda = models.OneToOneField(
        PedidoVenda,
        on_delete=models.PROTECT,
        related_name="contrato",
        verbose_name="Pedido de venda",
    )
    contract_date = models.DateField("Data do contrato", default=timezone.localdate)
    start_date = models.DateField("Início da vigência", default=timezone.localdate)
    end_date = models.DateField("Fim da vigência", blank=True, null=True)
    service_location = models.CharField("Local da prestação", max_length=255, blank=True)
    service_description = models.TextField("Objeto e escopo dos serviços")
    payment_terms = models.TextField("Condições de pagamento")
    client_representative = models.CharField(
        "Representante do contratante", max_length=255, blank=True
    )
    termination_notice_days = models.PositiveSmallIntegerField(
        "Aviso prévio para rescisão (dias)", default=30
    )
    additional_clauses = models.TextField("Condições adicionais", blank=True)
    status = models.CharField(
        "Status",
        max_length=24,
        choices=Status.choices,
        default=Status.RASCUNHO,
    )
    created_at = models.DateTimeField("Criado em", auto_now_add=True)
    updated_at = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        ordering = ["-contract_date", "-id"]
        verbose_name = "Contrato"
        verbose_name_plural = "Contratos"

    def clean(self):
        super().clean()
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "O fim da vigência deve ser posterior ao início."})

    @property
    def number(self):
        return f"CTR-{self.contract_date.year}-{self.pk:06d}" if self.pk else "Novo contrato"

    @property
    def cliente(self):
        return self.pedido_venda.proposta.conta.nome

    def __str__(self):
        return f"{self.number} - {self.pedido_venda.proposta.conta.nome}"


class ContaReceber(models.Model):
    class StatusPagamento(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        PAGO = "pago", "Pago"
        ATRASADO = "atrasado", "Atrasado"

    conta = models.ForeignKey(
        Conta,
        on_delete=models.CASCADE,
        related_name="contas_receber",
    )
    pedido_venda = models.ForeignKey(
        PedidoVenda,
        on_delete=models.CASCADE,
        related_name="contas_receber",
    )
    valor_parcela = models.DecimalField(max_digits=12, decimal_places=2)
    data_vencimento = models.DateField()
    status_pagamento = models.CharField(
        max_length=20,
        choices=StatusPagamento.choices,
        default=StatusPagamento.PENDENTE,
    )

    class Meta:
        ordering = ["data_vencimento"]
        verbose_name = "Conta a Receber"
        verbose_name_plural = "Contas a Receber"

    def __str__(self):
        return f"{self.conta.nome} - {self.valor_parcela}"


class Pagamento(models.Model):
    class MetodoPagamento(models.TextChoices):
        PIX = "pix", "Pix"
        BOLETO = "boleto", "Boleto"
        CARTAO = "cartao", "Cartão"
        TRANSFERENCIA = "transferencia", "Transferência"

    conta_receber = models.ForeignKey(
        ContaReceber,
        on_delete=models.CASCADE,
        related_name="pagamentos",
    )
    valor = models.DecimalField(max_digits=12, decimal_places=2)
    data_pagamento = models.DateField()
    metodo_pagamento = models.CharField(
        max_length=20,
        choices=MetodoPagamento.choices,
        default=MetodoPagamento.PIX,
    )

    class Meta:
        ordering = ["-data_pagamento"]
        verbose_name = "Pagamento"
        verbose_name_plural = "Pagamentos"

    def __str__(self):
        return f"Pagamento {self.pk} - {self.valor}"


class ContaPagar(models.Model):
    """Saída de dinheiro do escritório: aluguel, folha, fornecedores, custas, impostos…"""

    class Categoria(models.TextChoices):
        ALUGUEL = "aluguel", "Aluguel e condomínio"
        FOLHA = "folha", "Salários e pró-labore"
        ENCARGOS = "encargos", "Encargos e benefícios"
        IMPOSTOS = "impostos", "Impostos e taxas"
        CUSTAS = "custas", "Custas processuais"
        PARCEIROS = "parceiros", "Correspondentes e parceiros"
        SERVICOS = "servicos", "Serviços (contabilidade, TI, limpeza)"
        SISTEMAS = "sistemas", "Sistemas e assinaturas"
        CONSUMO = "consumo", "Água, luz, internet e telefone"
        MATERIAL = "material", "Material de escritório"
        MARKETING = "marketing", "Marketing"
        TARIFAS = "tarifas", "Tarifas bancárias"
        OUTROS = "outros", "Outros"

    class Status(models.TextChoices):
        A_PAGAR = "a_pagar", "A pagar"
        PAGO = "pago", "Pago"
        CANCELADO = "cancelado", "Cancelado"

    class FormaPagamento(models.TextChoices):
        PIX = "pix", "Pix"
        BOLETO = "boleto", "Boleto"
        TRANSFERENCIA = "transferencia", "Transferência"
        CARTAO_CREDITO = "cartao_credito", "Cartão de crédito"
        CARTAO_DEBITO = "cartao_debito", "Cartão de débito"
        DEBITO_AUTOMATICO = "debito_automatico", "Débito automático"
        DINHEIRO = "dinheiro", "Dinheiro"

    descricao = models.CharField("Descrição", max_length=255, help_text="Ex.: Aluguel da sala, Guia de custas, Contador.")
    favorecido = models.CharField("Favorecido", max_length=255, blank=True, help_text="Quem recebe o pagamento.")
    categoria = models.CharField("Categoria", max_length=20, choices=Categoria.choices, default=Categoria.OUTROS)
    valor = models.DecimalField("Valor", max_digits=12, decimal_places=2)
    data_vencimento = models.DateField("Vencimento")
    forma_pagamento = models.CharField(
        "Forma de pagamento", max_length=20, choices=FormaPagamento.choices, default=FormaPagamento.PIX
    )
    status = models.CharField("Status", max_length=20, choices=Status.choices, default=Status.A_PAGAR)
    data_pagamento = models.DateField("Data do pagamento", null=True, blank=True)
    valor_pago = models.DecimalField(
        "Valor pago", max_digits=12, decimal_places=2, null=True, blank=True,
        help_text="Com juros, multa ou desconto. Em branco, considera o valor da conta.",
    )
    cliente = models.ForeignKey(
        Conta, on_delete=models.SET_NULL, null=True, blank=True, related_name="contas_pagar",
        verbose_name="Cliente relacionado",
    )
    processo = models.ForeignKey(
        "juridico.Processo", on_delete=models.SET_NULL, null=True, blank=True, related_name="contas_pagar",
        verbose_name="Processo relacionado",
    )
    codigo_barras = models.CharField("Código de barras / chave Pix", max_length=255, blank=True)
    observacoes = models.TextField("Observações", blank=True)
    comissao = models.ForeignKey(
        "ComissaoParceiro", on_delete=models.SET_NULL, null=True, blank=True, related_name="contas_pagar",
        editable=False, verbose_name="Comissão de origem",
    )
    conta_receber_origem = models.ForeignKey(
        ContaReceber, on_delete=models.SET_NULL, null=True, blank=True, related_name="comissoes_geradas",
        editable=False, verbose_name="Recebimento que gerou a comissão",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="contas_pagar_criadas", editable=False,
    )
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["data_vencimento", "pk"]
        verbose_name = "Conta a pagar"
        verbose_name_plural = "Contas a pagar"

    def __str__(self):
        return f"{self.descricao} — R$ {self.valor}"

    @property
    def situacao(self):
        """Status exibido: considera vencimento para as contas em aberto."""
        if self.status != self.Status.A_PAGAR:
            return self.status
        hoje = timezone.localdate()
        if self.data_vencimento < hoje:
            return "atrasado"
        if self.data_vencimento == hoje:
            return "vence_hoje"
        return self.status

    @property
    def situacao_display(self):
        return {"atrasado": "Atrasada", "vence_hoje": "Vence hoje"}.get(self.situacao) or self.get_status_display()

    @property
    def valor_efetivo(self):
        return self.valor_pago if self.valor_pago is not None else self.valor


class ComissaoParceiro(models.Model):
    """Comissão de um parceiro/associado sobre uma venda (pedido de venda / contrato).

    Quando uma parcela da venda é marcada como paga em Contas a receber, o ERP cria a conta a pagar
    da comissão do parceiro, conforme a regra escolhida.
    """

    class Base(models.TextChoices):
        ENTRADA = "entrada", "Só na entrada"
        ENTRADA_PARCELAS = "entrada_parcelas", "Entrada + parcelas"
        PARCELAS = "parcelas", "A partir da primeira parcela (sem a entrada)"

    pedido_venda = models.ForeignKey(
        PedidoVenda, on_delete=models.CASCADE, related_name="comissoes", verbose_name="Venda (pedido)"
    )
    parceiro = models.ForeignKey(
        "juridico.Advogado", on_delete=models.PROTECT, related_name="comissoes", verbose_name="Parceiro / associado"
    )
    percentual = models.DecimalField("Comissão (%)", max_digits=5, decimal_places=2)
    base = models.CharField("Paga sobre", max_length=20, choices=Base.choices, default=Base.ENTRADA_PARCELAS)
    dias_para_pagar = models.PositiveSmallIntegerField(
        "Prazo para pagar (dias)", default=0, help_text="Dias após o recebimento do cliente para pagar o parceiro."
    )
    ativa = models.BooleanField("Ativa", default=True)
    observacoes = models.CharField("Observações", max_length=255, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-criado_em", "-pk"]
        verbose_name = "Comissão de parceiro"
        verbose_name_plural = "Comissões de parceiros"
        constraints = [
            models.UniqueConstraint(fields=["pedido_venda", "parceiro"], name="comissao_parceiro_unica_por_venda"),
        ]

    def __str__(self):
        return f"{self.parceiro.nome} — {self.percentual}% ({self.get_base_display()})"

    def clean(self):
        if self.percentual is not None and not (0 < self.percentual <= 100):
            raise ValidationError({"percentual": "Informe um percentual entre 0 e 100."})

    @property
    def cliente(self):
        return self.pedido_venda.proposta.conta

    def entrada(self):
        return self.pedido_venda.contas_receber.order_by("data_vencimento", "pk").first()

    def aplica_a(self, conta_receber):
        if conta_receber.pedido_venda_id != self.pedido_venda_id:
            return False
        eh_entrada = self.entrada() == conta_receber
        if self.base == self.Base.ENTRADA:
            return eh_entrada
        if self.base == self.Base.PARCELAS:
            return not eh_entrada
        return True

    def valor_sobre(self, valor):
        return (Decimal(valor) * self.percentual / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def total_gerado(self):
        return sum((c.valor for c in self.contas_pagar.exclude(status="cancelado")), Decimal(0))


def gerar_comissoes(conta_receber):
    """Cria (ou cancela) as contas a pagar de comissão ligadas a uma parcela recebida. Idempotente."""
    pago = conta_receber.status_pagamento == ContaReceber.StatusPagamento.PAGO
    existentes = {c.comissao_id: c for c in ContaPagar.objects.filter(conta_receber_origem=conta_receber)}
    if not pago:
        for conta in existentes.values():
            if conta.status == ContaPagar.Status.A_PAGAR:
                conta.status = ContaPagar.Status.CANCELADO
                conta.observacoes = (conta.observacoes + "\nCancelada: a parcela do cliente voltou para em aberto.").strip()
                conta.save(update_fields=["status", "observacoes", "atualizado_em"])
        return []
    criadas = []
    hoje = timezone.localdate()
    comissoes = ComissaoParceiro.objects.filter(pedido_venda=conta_receber.pedido_venda, ativa=True).select_related("parceiro")
    for comissao in comissoes:
        if not comissao.aplica_a(conta_receber):
            continue
        atual = existentes.get(comissao.pk)
        if atual:
            if atual.status == ContaPagar.Status.CANCELADO:
                atual.status = ContaPagar.Status.A_PAGAR
                atual.save(update_fields=["status", "atualizado_em"])
            continue
        parceiro = comissao.parceiro
        criadas.append(
            ContaPagar.objects.create(
                descricao=f"Comissão {comissao.percentual}% — {conta_receber.conta.nome}"[:255],
                favorecido=(parceiro.titular_conta or parceiro.nome)[:255],
                categoria=ContaPagar.Categoria.PARCEIROS,
                valor=comissao.valor_sobre(conta_receber.valor_parcela),
                data_vencimento=hoje + timedelta(days=comissao.dias_para_pagar),
                forma_pagamento=ContaPagar.FormaPagamento.PIX if parceiro.chave_pix else ContaPagar.FormaPagamento.TRANSFERENCIA,
                codigo_barras=parceiro.chave_pix[:255],
                cliente=conta_receber.conta,
                observacoes=(
                    f"Gerada automaticamente: parcela de R$ {conta_receber.valor_parcela} com vencimento "
                    f"{conta_receber.data_vencimento:%d/%m/%Y} recebida. {parceiro.dados_bancarios}"
                ).strip(),
                comissao=comissao,
                conta_receber_origem=conta_receber,
            )
        )
    return criadas


class TipoLancamento(models.TextChoices):
    ENTRADA = "entrada", "Entrada"
    SAIDA = "saida", "Saída"


class CategoriaFinanceira(models.Model):
    """Categoria dos lançamentos: Entrada = contas a receber (CR), Saída = contas a pagar (CP)."""

    tipo = models.CharField("Tipo", max_length=10, choices=TipoLancamento.choices)
    nome = models.CharField("Categoria", max_length=100)
    ativa = models.BooleanField("Ativa", default=True, help_text="Inativas somem da lista ao lançar.")

    class Meta:
        ordering = ["tipo", "nome"]
        verbose_name = "Categoria financeira"
        verbose_name_plural = "Categorias financeiras"
        constraints = [
            models.UniqueConstraint(fields=["tipo", "nome"], name="categoria_financeira_unica_por_tipo"),
        ]

    def __str__(self):
        return self.nome

    @property
    def sigla(self):
        return "CR" if self.tipo == TipoLancamento.ENTRADA else "CP"


class Lancamento(models.Model):
    """Linha do controle financeiro (livro caixa): uma entrada ou uma saída de dinheiro."""

    data = models.DateField("Data", default=timezone.localdate)
    tipo = models.CharField("Tipo", max_length=10, choices=TipoLancamento.choices)
    categoria = models.ForeignKey(
        CategoriaFinanceira, on_delete=models.PROTECT, related_name="lancamentos", verbose_name="Categoria"
    )
    descricao = models.CharField("Descrição / detalhamento", max_length=255)
    valor = models.DecimalField("Valor (R$)", max_digits=12, decimal_places=2)
    forma_pagamento = models.CharField(
        "Forma de pagamento", max_length=20, choices=ContaPagar.FormaPagamento.choices, blank=True
    )
    observacoes = models.CharField("Observações", max_length=255, blank=True)
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="lancamentos_criados", editable=False,
    )
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["data", "pk"]
        verbose_name = "Lançamento"
        verbose_name_plural = "Lançamentos"

    def __str__(self):
        return f"{self.data:%d/%m/%Y} · {self.descricao}"

    def clean(self):
        if self.valor is not None and self.valor <= 0:
            raise ValidationError({"valor": "Informe um valor maior que zero."})
        if self.categoria_id and self.tipo and self.categoria.tipo != self.tipo:
            raise ValidationError(
                {"categoria": f"A categoria “{self.categoria}” é de {self.categoria.get_tipo_display().lower()}."}
            )

    @property
    def entrada(self):
        return self.valor if self.tipo == TipoLancamento.ENTRADA else None

    @property
    def saida(self):
        return self.valor if self.tipo == TipoLancamento.SAIDA else None


TAXAS_CARTAO_PADRAO = (
    (1, "3.99"), (2, "5.99"), (3, "6.99"), (4, "7.89"), (5, "8.79"),
    (6, "9.59"), (7, "10.49"), (8, "11.49"), (9, "13.99"), (10, "14.99"),
)


class TaxaCartao(models.Model):
    """Taxa do cartão de crédito por número de parcelas (a maquininha/conta desconta do valor)."""

    parcelas = models.PositiveSmallIntegerField("Parcelas", unique=True)
    percentual = models.DecimalField("Taxa (%)", max_digits=5, decimal_places=2)

    class Meta:
        ordering = ["parcelas"]
        verbose_name = "Taxa do cartão"
        verbose_name_plural = "Taxas do cartão de crédito"

    def __str__(self):
        return f"{self.parcelas}x — {self.percentual}%"

    def clean(self):
        if not 1 <= (self.parcelas or 0) <= 21:
            raise ValidationError({"parcelas": "Use de 1 a 21 parcelas."})
        if self.percentual is not None and not (0 <= self.percentual < 100):
            raise ValidationError({"percentual": "Informe um percentual entre 0 e 99,99."})

    def liquido(self, valor):
        """Quanto o escritório recebe de uma venda de `valor` no cartão."""
        return (Decimal(valor) * (Decimal(100) - self.percentual) / Decimal(100)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    def valor_com_repasse(self, liquido_desejado):
        """Valor a cobrar do cliente para o escritório receber `liquido_desejado` (taxa repassada)."""
        from decimal import ROUND_UP

        return (Decimal(liquido_desejado) * Decimal(100) / (Decimal(100) - self.percentual)).quantize(
            Decimal("0.01"), rounding=ROUND_UP
        )


class ConfiguracaoCobranca(models.Model):
    """Conta em um banco/plataforma de cobrança (boleto, Pix e cartão com baixa automática).

    Pode haver várias contas (ex.: Inter para boleto/Pix e Mercado Pago para cartão); uma é a padrão.
    """

    class Provedor(models.TextChoices):
        ASAAS = "asaas", "Asaas"
        INTER = "inter", "Banco Inter"
        MERCADOPAGO = "mercadopago", "Mercado Pago"
        EFI = "efi", "Efí (antiga Gerencianet)"

    class Ambiente(models.TextChoices):
        SANDBOX = "sandbox", "Testes (sandbox)"
        PRODUCAO = "producao", "Produção"

    nome = models.CharField("Apelido da conta", max_length=60, blank=True, help_text="Ex.: Inter — conta principal.")
    provedor = models.CharField("Banco / plataforma", max_length=20, choices=Provedor.choices, default=Provedor.ASAAS)
    ambiente = models.CharField("Ambiente", max_length=10, choices=Ambiente.choices, default=Ambiente.SANDBOX)
    padrao = models.BooleanField("Conta padrão", default=False, help_text="Sugerida ao gerar cobranças.")
    api_key_encrypted = models.BinaryField(editable=False, default=bytes)
    api_key_hint = models.CharField(max_length=8, blank=True, editable=False)
    client_id = models.CharField("Client ID", max_length=200, blank=True)
    client_secret_encrypted = models.BinaryField(editable=False, default=bytes)
    certificado_encrypted = models.BinaryField(editable=False, default=bytes)
    chave_privada_encrypted = models.BinaryField(editable=False, default=bytes)
    certificado_info = models.CharField(max_length=255, blank=True, editable=False)
    conta_corrente = models.CharField(
        "Conta corrente", max_length=20, blank=True, help_text="Banco Inter: só se a aplicação atender mais de uma conta."
    )
    webhook_token = models.CharField(max_length=64, editable=False, default="")
    ativa = models.BooleanField("Integração ativa", default=True)
    multa_percentual = models.DecimalField(
        "Multa por atraso (%)", max_digits=5, decimal_places=2, default=Decimal("2.00"),
        help_text="Máximo legal de 2%.",
    )
    juros_mensal = models.DecimalField(
        "Juros ao mês (%)", max_digits=5, decimal_places=2, default=Decimal("1.00"), help_text="Máximo legal de 1% ao mês."
    )
    dias_vencimento_padrao = models.PositiveSmallIntegerField(
        "Prazo padrão (dias)", default=3, help_text="Usado quando a parcela já venceu ao gerar a cobrança."
    )
    ultimo_teste_em = models.DateTimeField(null=True, blank=True, editable=False)
    ultimo_teste_ok = models.BooleanField(default=False, editable=False)
    ultimo_teste_mensagem = models.CharField(max_length=500, blank=True, editable=False)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-padrao", "nome", "pk"]
        verbose_name = "Conta de cobrança"
        verbose_name_plural = "Contas de cobrança"

    def __str__(self):
        return self.nome or f"{self.get_provedor_display()} — {self.get_ambiente_display()}"

    @property
    def tem_chave(self):
        """Tem as credenciais mínimas para falar com o banco."""
        if self.provedor in (self.Provedor.ASAAS, self.Provedor.MERCADOPAGO):
            return bool(self.api_key_encrypted)
        if self.provedor == self.Provedor.INTER:
            return bool(self.client_id and self.client_secret_encrypted and self.certificado_encrypted and self.chave_privada_encrypted)
        return bool(self.client_id and self.client_secret_encrypted)

    @property
    def utilizavel(self):
        return self.ativa and self.tem_chave

    def clean(self):
        if self.multa_percentual is not None and not (0 <= self.multa_percentual <= 2):
            raise ValidationError({"multa_percentual": "A multa deve ficar entre 0 e 2%."})
        if self.juros_mensal is not None and not (0 <= self.juros_mensal <= 1):
            raise ValidationError({"juros_mensal": "Os juros devem ficar entre 0 e 1% ao mês."})

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.padrao:
            ConfiguracaoCobranca.objects.exclude(pk=self.pk).filter(padrao=True).update(padrao=False)


class Cobranca(models.Model):
    """Cobrança emitida no banco para uma parcela de Contas a receber."""

    class Forma(models.TextChoices):
        BOLETO = "boleto", "Boleto"
        PIX = "pix", "Pix"
        CARTAO = "cartao", "Cartão de crédito"
        LIVRE = "livre", "Cliente escolhe (boleto, Pix ou cartão)"

    class Status(models.TextChoices):
        PENDENTE = "pendente", "Aguardando pagamento"
        PAGA = "paga", "Paga"
        VENCIDA = "vencida", "Vencida"
        CANCELADA = "cancelada", "Cancelada"
        ESTORNADA = "estornada", "Estornada"
        ERRO = "erro", "Erro"

    conta_receber = models.ForeignKey(
        ContaReceber, on_delete=models.CASCADE, related_name="cobrancas", verbose_name="Parcela"
    )
    configuracao = models.ForeignKey(
        ConfiguracaoCobranca, on_delete=models.PROTECT, null=True, related_name="cobrancas", verbose_name="Conta"
    )
    provedor = models.CharField(max_length=20, default=ConfiguracaoCobranca.Provedor.ASAAS)
    forma = models.CharField("Forma de pagamento", max_length=10, choices=Forma.choices, default=Forma.LIVRE)
    parcelas_cartao = models.PositiveSmallIntegerField("Parcelas no cartão", default=1)
    valor = models.DecimalField("Valor cobrado", max_digits=12, decimal_places=2)
    taxa_repassada = models.BooleanField("Taxa do cartão repassada ao cliente", default=False)
    taxa_percentual = models.DecimalField("Taxa do cartão (%)", max_digits=5, decimal_places=2, null=True, blank=True)
    vencimento = models.DateField("Vencimento")
    status = models.CharField("Status", max_length=12, choices=Status.choices, default=Status.PENDENTE)
    id_externo = models.CharField("ID no banco", max_length=60, blank=True, db_index=True)
    link_pagamento = models.URLField("Link de pagamento", max_length=500, blank=True)
    link_boleto = models.URLField("PDF do boleto", max_length=500, blank=True)
    linha_digitavel = models.CharField("Linha digitável", max_length=120, blank=True)
    pix_copia_cola = models.TextField("Pix copia e cola", blank=True)
    pix_qrcode = models.TextField("QR Code Pix (base64)", blank=True)
    valor_pago = models.DecimalField("Valor pago", max_digits=12, decimal_places=2, null=True, blank=True)
    valor_liquido = models.DecimalField("Valor líquido recebido", max_digits=12, decimal_places=2, null=True, blank=True)
    pago_em = models.DateField("Pago em", null=True, blank=True)
    pagamento = models.ForeignKey(
        Pagamento, on_delete=models.SET_NULL, null=True, blank=True, related_name="cobrancas", editable=False,
        verbose_name="Pagamento registrado",
    )
    mensagem = models.CharField("Última mensagem do banco", max_length=500, blank=True)
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="cobrancas_criadas"
    )
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-criado_em", "-pk"]
        verbose_name = "Cobrança"
        verbose_name_plural = "Cobranças"

    def __str__(self):
        return f"Cobrança #{self.pk} — {self.conta_receber.conta.nome} — R$ {self.valor}"

    @property
    def cliente(self):
        return self.conta_receber.conta

    @property
    def referencia(self):
        return f"erp-cr-{self.conta_receber_id}-cob-{self.pk}"

    @property
    def descricao(self):
        parcela = self.conta_receber
        return f"Parcela de {parcela.data_vencimento:%d/%m/%Y} — pedido {parcela.pedido_venda_id}"[:200]

    @property
    def em_aberto(self):
        return self.status in (self.Status.PENDENTE, self.Status.VENCIDA)


class ClienteCobranca(models.Model):
    """Cadastro do cliente na plataforma de cobrança (evita duplicar o cliente lá)."""

    conta = models.ForeignKey(Conta, on_delete=models.CASCADE, related_name="cadastros_cobranca")
    configuracao = models.ForeignKey(ConfiguracaoCobranca, on_delete=models.CASCADE, related_name="clientes")
    id_externo = models.CharField(max_length=60)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["conta", "configuracao"], name="cliente_cobranca_unico"),
        ]


class TransacaoConciliada(models.Model):
    """Crédito do extrato bancário (OFX) já usado para dar baixa numa parcela: evita baixa em dobro."""

    banco = models.CharField("Banco/conta do extrato", max_length=60, blank=True)
    fitid = models.CharField("ID da transação no extrato", max_length=120)
    data = models.DateField("Data")
    valor = models.DecimalField("Valor", max_digits=12, decimal_places=2)
    descricao = models.CharField("Descrição no extrato", max_length=255, blank=True)
    conta_receber = models.ForeignKey(
        ContaReceber, on_delete=models.SET_NULL, null=True, blank=True, related_name="conciliacoes"
    )
    pagamento = models.ForeignKey(Pagamento, on_delete=models.SET_NULL, null=True, blank=True, related_name="conciliacoes")
    ignorada = models.BooleanField("Marcada como não sendo de cliente", default=False)
    conciliado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    conciliado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-data", "-pk"]
        verbose_name = "Transação conciliada"
        verbose_name_plural = "Transações conciliadas"
        constraints = [models.UniqueConstraint(fields=["banco", "fitid"], name="transacao_conciliada_unica")]

    def __str__(self):
        return f"{self.data:%d/%m/%Y} R$ {self.valor} — {self.descricao}"
