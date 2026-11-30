from rest_framework import serializers

from .models import (
    Audiencia,
    IntegracaoTribunal,
    Movimentacao,
    Prazo,
    Processo,
    Publicacao,
    Tarefa,
)


class ProcessoSerializer(serializers.ModelSerializer):
    cliente_nome = serializers.CharField(source="cliente.nome", read_only=True)
    responsavel_nome = serializers.CharField(
        source="responsavel.get_full_name",
        read_only=True,
    )
    area_display = serializers.CharField(source="get_area_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Processo
        fields = (
            "id",
            "numero_cnj",
            "titulo",
            "cliente",
            "cliente_nome",
            "parte_contraria",
            "tribunal",
            "vara",
            "area",
            "area_display",
            "status",
            "status_display",
            "responsavel",
            "responsavel_nome",
            "valor_causa",
            "observacoes",
            "criado_em",
            "atualizado_em",
        )
        read_only_fields = ("id", "criado_em", "atualizado_em")

    def validate_numero_cnj(self, value):
        compact = "".join(value.split())
        if len(compact) < 20:
            raise serializers.ValidationError(
                "Informe um número CNJ válido com pelo menos 20 caracteres."
            )
        return compact


class MovimentacaoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Movimentacao
        fields = "__all__"
        read_only_fields = ("id", "criada_em")


class PrazoSerializer(serializers.ModelSerializer):
    processo_numero = serializers.CharField(
        source="processo.numero_cnj",
        read_only=True,
    )
    responsavel_nome = serializers.CharField(
        source="responsavel.get_full_name",
        read_only=True,
    )
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Prazo
        fields = "__all__"
        read_only_fields = ("id", "criado_em")


class TarefaSerializer(serializers.ModelSerializer):
    responsavel_nome = serializers.CharField(
        source="responsavel.get_full_name",
        read_only=True,
    )
    prioridade_display = serializers.CharField(
        source="get_prioridade_display",
        read_only=True,
    )
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Tarefa
        fields = "__all__"
        read_only_fields = ("id", "criada_em", "proxima_criada")


class PublicacaoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Publicacao
        fields = "__all__"
        read_only_fields = ("id", "capturada_em", "processada", "descartada", "tratada_em")


class AudienciaSerializer(serializers.ModelSerializer):
    class Meta:
        model = Audiencia
        fields = "__all__"
        read_only_fields = ("id", "criada_em", "atualizada_em")

    def validate(self, attrs):
        attrs = super().validate(attrs)
        tipo = attrs.get("tipo", getattr(self.instance, "tipo", Audiencia.Tipo.AUDIENCIA))
        processo = attrs.get("processo", getattr(self.instance, "processo", None))
        if tipo == Audiencia.Tipo.AUDIENCIA and not processo:
            raise serializers.ValidationError({"processo": "Informe o processo da audiência."})
        return attrs


class IntegracaoTribunalSerializer(serializers.ModelSerializer):
    class Meta:
        model = IntegracaoTribunal
        fields = (
            "id",
            "nome",
            "provider",
            "uf",
            "tribunal",
            "endpoint",
            "ativo",
            "ultima_sincronizacao",
            "criado_em",
        )
        read_only_fields = ("id", "ultima_sincronizacao", "criado_em")
