import re
from pathlib import Path

from cryptography.hazmat.primitives.serialization import pkcs12
from django import forms
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.utils import timezone

from core.cep import atributos_campo_cep, formatar_cep
from core.models import A1Certificate, AIConfiguration, CompanyProfile, IntegracaoAPI, SMTPConfiguration
from core.secure_storage import encrypt_bytes, encrypt_text, validate_encryption_key
from financeiro.models import ConfiguracaoCobranca


LOGO_CONTENT_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
COLOR_FIELDS = ("primary_color", "sidebar_color", "accent_color")
COLOR_HELP = "Digite o código hexadecimal (#0B7A83) ou RGB (11, 122, 131), ou escolha na paleta."


def parse_color(value):
    """Converte #RGB, #RRGGBB, RRGGBB, rgb(r, g, b) ou "r, g, b" em #RRGGBB."""
    text = (value or "").strip()
    hex_match = re.fullmatch(r"#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})", text)
    if hex_match:
        digits = hex_match.group(1)
        if len(digits) == 3:
            digits = "".join(ch * 2 for ch in digits)
        return f"#{digits.upper()}"
    rgb_match = re.fullmatch(
        r"(?:rgba?\s*\(\s*)?(\d{1,3})\s*[,;\s]\s*(\d{1,3})\s*[,;\s]\s*(\d{1,3})\s*\)?",
        text,
        re.IGNORECASE,
    )
    if rgb_match:
        channels = [int(part) for part in rgb_match.groups()]
        if all(0 <= channel <= 255 for channel in channels):
            return "#" + "".join(f"{channel:02X}" for channel in channels)
    raise ValidationError("Cor inválida. Use #RRGGBB (ex.: #0B7A83) ou R, G, B de 0 a 255 (ex.: 11, 122, 131).")


class CompanyProfileForm(forms.ModelForm):
    cnpj = forms.CharField(
        label="CNPJ",
        max_length=18,
        help_text="Informe com ou sem pontuação; aceita o novo padrão alfanumérico.",
    )
    logo = forms.FileField(
        label="Logo",
        required=False,
        help_text="PNG, JPG ou WebP de até 2 MB. Em branco, mantém o logo atual.",
        widget=forms.ClearableFileInput(
            attrs={"accept": "image/png,image/jpeg,image/webp"}
        ),
    )
    remove_logo = forms.BooleanField(label="Remover logo atual", required=False)

    class Meta:
        model = CompanyProfile
        exclude = ("created_at", "updated_at")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name in COLOR_FIELDS:
            field = self.fields[field_name]
            field.required = False
            # O modelo guarda #RRGGBB; o formulário também aceita RGB e converte em _clean_color.
            field.max_length = 32
            field.validators = []
            field.help_text = COLOR_HELP
            field.widget = forms.TextInput(
                attrs={
                    "class": "vTextField color-code-input",
                    "data-color-input": field_name,
                    "maxlength": "32",
                    "placeholder": "#0B7A83 ou 11, 122, 131",
                    "autocomplete": "off",
                    "spellcheck": "false",
                }
            )
        if "heading_font" in self.fields:
            self.fields["heading_font"].required = False
        if not self.instance.has_logo:
            del self.fields["remove_logo"]

    def _clean_color(self, field_name):
        value = self.cleaned_data.get(field_name)
        if not value:
            return (
                getattr(self.instance, field_name)
                if self.instance.pk
                else CompanyProfile._meta.get_field(field_name).get_default()
            )
        return parse_color(value)

    def clean_heading_font(self):
        return self.cleaned_data.get("heading_font") or (
            self.instance.heading_font if self.instance.pk else CompanyProfile.HeadingFont.PADRAO
        )

    def clean_primary_color(self):
        return self._clean_color("primary_color")

    def clean_accent_color(self):
        return self._clean_color("accent_color")

    def clean_sidebar_color(self):
        return self._clean_color("sidebar_color")

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        if not logo:
            return None
        if logo.size > 2 * 1024 * 1024:
            raise ValidationError("O logo não pode exceder 2 MB.")
        if Path(logo.name).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            raise ValidationError("Envie um logo PNG, JPG ou WebP.")
        try:
            from PIL import Image

            image = Image.open(logo)
            image.verify()
            if image.format not in LOGO_CONTENT_TYPES:
                raise ValidationError("Envie um logo PNG, JPG ou WebP.")
            if image.width > 2048 or image.height > 2048:
                raise ValidationError("As dimensões do logo não podem exceder 2048 px.")
            logo.erp_content_type = LOGO_CONTENT_TYPES[image.format]
        except ValidationError:
            raise
        except Exception as exc:
            raise ValidationError("O arquivo enviado não é uma imagem válida.") from exc
        finally:
            logo.seek(0)
        return logo

    def clean_cnpj(self):
        return re.sub(r"[\s./-]", "", self.cleaned_data["cnpj"]).upper()

    def save(self, commit=True):
        instance = super().save(commit=False)
        logo = self.cleaned_data.get("logo")
        if logo:
            instance.logo_data = logo.read()
            instance.logo_content_type = logo.erp_content_type
        elif self.cleaned_data.get("remove_logo"):
            instance.logo_data = b""
            instance.logo_content_type = ""
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class CompanyVisualIdentityForm(CompanyProfileForm):
    field_order = (
        "legal_name",
        "trade_name",
        "cnpj",
        "logo",
        "remove_logo",
    )

    class Meta:
        model = CompanyProfile
        fields = (
            "legal_name",
            "trade_name",
            "cnpj",
            "primary_color",
            "sidebar_color",
            "accent_color",
            "heading_font",
        )


class CompanyDataForm(forms.ModelForm):
    """Dados cadastrais da empresa (o logo e as cores ficam em Identidade visual)."""

    cnpj = forms.CharField(
        label="CNPJ",
        max_length=18,
        help_text="Com ou sem pontuação; aceita o novo padrão alfanumérico.",
    )

    class Meta:
        model = CompanyProfile
        fields = (
            "legal_name",
            "trade_name",
            "cnpj",
            "tax_regime",
            "cnae",
            "municipal_registration",
            "state_registration",
            "postal_code",
            "street",
            "street_number",
            "address_complement",
            "neighborhood",
            "city",
            "state",
            "phone",
            "email",
        )
        widgets = {
            "phone": forms.TextInput(attrs={"inputmode": "tel", "autocomplete": "tel"}),
            "state": forms.TextInput(attrs={"maxlength": 2, "style": "text-transform: uppercase"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["postal_code"].widget.attrs.update(
            atributos_campo_cep(
                {
                    "logradouro": "id_street",
                    "bairro": "id_neighborhood",
                    "cidade": "id_city",
                    "uf": "id_state",
                },
                foco="id_street_number",
            )
        )

    def clean_postal_code(self):
        return formatar_cep(self.cleaned_data.get("postal_code"))

    def clean_cnpj(self):
        return re.sub(r"[\s./-]", "", self.cleaned_data["cnpj"]).upper()

    def clean_state(self):
        return (self.cleaned_data.get("state") or "").upper()


class SMTPConfigurationForm(forms.ModelForm):
    smtp_password = forms.CharField(
        label="Senha SMTP",
        required=False,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="A senha é criptografada e nunca é exibida. Em branco, mantém a senha atual.",
    )

    class Meta:
        model = SMTPConfiguration
        fields = (
            "host",
            "port",
            "username",
            "from_email",
            "use_tls",
            "use_ssl",
            "timeout",
            "is_active",
        )

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("use_tls") and cleaned_data.get("use_ssl"):
            raise ValidationError("Use TLS ou SSL, não os dois ao mesmo tempo.")
        password = cleaned_data.get("smtp_password")
        if not self.instance.pk and not password:
            self.add_error("smtp_password", "Informe a senha SMTP.")
        elif cleaned_data.get("is_active") and not password and not self.instance.password_encrypted:
            self.add_error("smtp_password", "Informe a senha para ativar o SMTP.")
        if password:
            try:
                validate_encryption_key()
            except ImproperlyConfigured as exc:
                self.add_error("smtp_password", str(exc))
        return cleaned_data

    def save(self, commit=True):
        instance = super().save(commit=False)
        password = self.cleaned_data.get("smtp_password")
        if password:
            instance.password_encrypted = encrypt_text(password)
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class A1CertificateForm(forms.ModelForm):
    certificate_file = forms.FileField(
        label="Arquivo do certificado A1 (.pfx ou .p12)",
        required=False,
    )
    certificate_password = forms.CharField(
        label="Senha do certificado",
        required=False,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    class Meta:
        model = A1Certificate
        fields = ()

    def clean_certificate_file(self):
        certificate_file = self.cleaned_data.get("certificate_file")
        if not certificate_file:
            return None
        if Path(certificate_file.name).suffix.lower() not in {".pfx", ".p12"}:
            raise ValidationError("Envie um arquivo .pfx ou .p12.")
        if certificate_file.size > 5 * 1024 * 1024:
            raise ValidationError("O arquivo do certificado não pode exceder 5 MB.")
        return certificate_file

    def clean(self):
        cleaned_data = super().clean()
        certificate_file = cleaned_data.get("certificate_file")
        password = cleaned_data.get("certificate_password")
        if not self.instance.pk and not certificate_file:
            self.add_error("certificate_file", "Selecione o certificado A1.")
            return cleaned_data
        if certificate_file and not password:
            self.add_error("certificate_password", "Informe a senha do certificado.")
            return cleaned_data
        if certificate_file:
            try:
                validate_encryption_key()
            except ImproperlyConfigured as exc:
                self.add_error("certificate_file", str(exc))
                return cleaned_data
        if not certificate_file:
            return cleaned_data

        data = certificate_file.read()
        certificate_file.seek(0)
        try:
            private_key, certificate, _additional = pkcs12.load_key_and_certificates(
                data,
                password.encode("utf-8"),
            )
        except (ValueError, TypeError) as exc:
            raise ValidationError(
                "Não foi possível validar o certificado. Confira o arquivo e a senha."
            ) from exc
        if private_key is None or certificate is None:
            raise ValidationError("O arquivo não contém um certificado A1 válido.")
        valid_until = certificate.not_valid_after_utc
        if valid_until <= timezone.now():
            raise ValidationError("O certificado A1 está vencido.")

        cleaned_data["certificate_payload"] = {
            "file": encrypt_bytes(data),
            "password": encrypt_text(password),
            "filename": Path(certificate_file.name).name[:255],
            "serial_number": str(certificate.serial_number),
            "valid_until": valid_until,
        }
        return cleaned_data

    def save(self, commit=True):
        instance = super().save(commit=False)
        payload = self.cleaned_data.get("certificate_payload")
        if payload:
            instance.encrypted_file = payload["file"]
            instance.encrypted_password = payload["password"]
            instance.original_filename = payload["filename"]
            instance.serial_number = payload["serial_number"]
            instance.valid_until = payload["valid_until"]
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class AIConfigurationForm(forms.ModelForm):
    api_key = forms.CharField(
        label="Chave de API",
        required=False,
        strip=True,
        widget=forms.PasswordInput(
            attrs={"autocomplete": "off", "class": "form-control", "spellcheck": "false"}
        ),
        help_text="Criptografada no banco e nunca exibida. Em branco, mantém a chave atual.",
    )

    class Meta:
        model = AIConfiguration
        fields = (
            "provider",
            "model",
            "api_key",
            "is_active",
            "monthly_token_limit",
            "enable_publications",
            "enable_case_summary",
            "enable_assistant",
            "enable_drafts",
            "enable_whatsapp",
            "enable_support",
        )
        widgets = {
            "provider": forms.Select(attrs={"class": "form-select"}),
            "model": forms.TextInput(attrs={"class": "form-control", "list": "ai-model-options"}),
            "monthly_token_limit": forms.NumberInput(attrs={"class": "form-control", "step": "1000"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["model"].help_text = (
            "Para Claude, escolha na lista. Para OpenAI e Gemini, informe o nome exato do "
            "modelo liberado na sua conta."
        )
        if self.instance.pk and self.instance.api_key_hint:
            self.fields["api_key"].help_text = (
                f"Chave atual termina em …{self.instance.api_key_hint}. "
                "Em branco, mantém a chave atual."
            )

    def clean(self):
        cleaned_data = super().clean()
        api_key = cleaned_data.get("api_key")
        if not api_key and not self.instance.has_api_key:
            self.add_error("api_key", "Informe a chave de API do provedor.")
        if api_key:
            if len(api_key) < 20 or any(char.isspace() for char in api_key):
                self.add_error("api_key", "A chave informada não parece válida.")
            try:
                validate_encryption_key()
            except ImproperlyConfigured as exc:
                self.add_error("api_key", str(exc))
        return cleaned_data

    def save(self, commit=True):
        instance = super().save(commit=False)
        api_key = self.cleaned_data.get("api_key")
        if api_key:
            instance.api_key_encrypted = encrypt_text(api_key)
            instance.api_key_hint = api_key[-4:]
            instance.last_test_at = None
            instance.last_test_ok = False
            instance.last_test_message = ""
        if commit:
            instance.save()
        return instance


class ConfiguracaoCobrancaForm(forms.ModelForm):
    """Conta bancária de cobrança. Os campos de credencial mudam conforme o banco escolhido."""

    api_key = forms.CharField(
        label="Chave de API / Access Token", required=False, strip=True,
        widget=forms.PasswordInput(attrs={"autocomplete": "off", "class": "form-control", "spellcheck": "false"}),
    )
    client_secret = forms.CharField(
        label="Client Secret", required=False, strip=True,
        widget=forms.PasswordInput(attrs={"autocomplete": "off", "class": "form-control", "spellcheck": "false"}),
    )
    certificado = forms.FileField(label="Certificado da aplicação (.crt)", required=False)
    chave_privada = forms.FileField(label="Chave da aplicação (.key)", required=False)

    class Meta:
        model = ConfiguracaoCobranca
        fields = (
            "nome", "ambiente", "client_id", "conta_corrente", "padrao", "ativa",
            "multa_percentual", "juros_mensal", "dias_vencimento_padrao",
        )
        widgets = {
            "nome": forms.TextInput(attrs={"class": "form-control"}),
            "ambiente": forms.Select(attrs={"class": "form-select"}),
            "client_id": forms.TextInput(attrs={"class": "form-control", "autocomplete": "off", "spellcheck": "false"}),
            "conta_corrente": forms.TextInput(attrs={"class": "form-control"}),
            "multa_percentual": forms.NumberInput(attrs={"class": "form-control", "step": "0.01"}),
            "juros_mensal": forms.NumberInput(attrs={"class": "form-control", "step": "0.01"}),
            "dias_vencimento_padrao": forms.NumberInput(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, provedor, **kwargs):
        from financeiro.bancos import PROVEDORES

        super().__init__(*args, **kwargs)
        self.provedor = provedor
        self.banco = PROVEDORES[provedor]
        campos = set(self.banco.campos)
        for nome in ("api_key", "client_id", "client_secret", "certificado", "chave_privada", "conta_corrente"):
            if nome not in campos:
                del self.fields[nome]
        instancia = self.instance
        dica = "Criptografado no banco e nunca exibido. Em branco, mantém o atual."
        if "api_key" in self.fields:
            self.fields["api_key"].help_text = (
                f"Atual termina em …{instancia.api_key_hint}. {dica}" if instancia.pk and instancia.api_key_encrypted else
                ("No Asaas: Integrações → Chaves de API." if provedor == "asaas" else "Mercado Pago: Credenciais → Access Token.")
            )
        if "client_secret" in self.fields:
            self.fields["client_secret"].help_text = dica if instancia.client_secret_encrypted else "Fornecido junto com o Client ID."
        if "certificado" in self.fields:
            self.fields["certificado"].help_text = instancia.certificado_info or "Arquivo .crt baixado na criação da integração."
            self.fields["chave_privada"].help_text = "Enviada." if instancia.chave_privada_encrypted else "Arquivo .key baixado junto com o certificado."
        self.fields["nome"].initial = self.fields["nome"].initial or self.banco.nome

    def _ler_pem(self, campo, marcador):
        arquivo = self.cleaned_data.get(campo)
        if not arquivo:
            return None
        if arquivo.size > 64 * 1024:
            self.add_error(campo, "Arquivo grande demais.")
            return None
        conteudo = arquivo.read()
        if marcador.encode() not in conteudo:
            self.add_error(campo, "Arquivo inválido: envie o arquivo em formato PEM (texto começando com -----BEGIN).")
            return None
        return conteudo

    def clean(self):
        cleaned = super().clean()
        inst = self.instance
        if "api_key" in self.fields:
            chave = cleaned.get("api_key")
            if not chave and not inst.api_key_encrypted:
                self.add_error("api_key", "Informe a chave.")
            if chave and (len(chave) < 20 or any(ch.isspace() for ch in chave)):
                self.add_error("api_key", "A chave informada não parece válida.")
        if "client_id" in self.fields and not cleaned.get("client_id"):
            self.add_error("client_id", "Informe o Client ID.")
        if "client_secret" in self.fields and not cleaned.get("client_secret") and not inst.client_secret_encrypted:
            self.add_error("client_secret", "Informe o Client Secret.")
        if "certificado" in self.fields:
            self._certificado = self._ler_pem("certificado", "-----BEGIN CERTIFICATE")
            self._chave = self._ler_pem("chave_privada", "PRIVATE KEY")
            if not self._certificado and not inst.certificado_encrypted and "certificado" not in self.errors:
                self.add_error("certificado", "Envie o certificado da aplicação.")
            if not self._chave and not inst.chave_privada_encrypted and "chave_privada" not in self.errors:
                self.add_error("chave_privada", "Envie a chave da aplicação.")
        if any(cleaned.get(c) for c in ("api_key", "client_secret")) or getattr(self, "_certificado", None):
            try:
                validate_encryption_key()
            except ImproperlyConfigured as exc:
                raise forms.ValidationError(str(exc)) from exc
        return cleaned

    def save(self, commit=True):
        from financeiro.cobranca import garantir_webhook_token, salvar_chave, salvar_segredos

        instance = super().save(commit=False)
        instance.provedor = self.provedor
        if self.cleaned_data.get("api_key"):
            salvar_chave(instance, self.cleaned_data["api_key"])
        salvar_segredos(
            instance, client_secret=self.cleaned_data.get("client_secret"),
            certificado=getattr(self, "_certificado", None), chave_privada=getattr(self, "_chave", None),
        )
        if not ConfiguracaoCobranca.objects.exclude(pk=instance.pk).exists():
            instance.padrao = True  # a primeira conta vira a padrão
        if commit:
            instance.save()
            garantir_webhook_token(instance)
        return instance


class IntegracaoAPIForm(forms.ModelForm):
    chave = forms.CharField(
        label="Chave / token",
        required=False,
        strip=True,
        widget=forms.PasswordInput(attrs={"autocomplete": "off", "class": "form-control", "spellcheck": "false"}),
        help_text="Criptografada no banco e nunca exibida. Em branco, mantém a atual.",
    )

    class Meta:
        model = IntegracaoAPI
        fields = ("endereco", "chave", "ativa")
        widgets = {"endereco": forms.URLInput(attrs={"class": "form-control"})}

    def __init__(self, *args, servico, **kwargs):
        super().__init__(*args, **kwargs)
        self.servico = servico
        if servico != "djen":
            del self.fields["endereco"]
        else:
            self.fields["endereco"].label = "Endereço do ponto de acesso"
            self.fields["endereco"].help_text = "Ex.: https://seu-projeto.vercel.app/api/comunicacao"
            self.fields["chave"].label = "Senha do ponto de acesso (PROXY_TOKEN)"
        if servico == "datajud":
            self.fields["chave"].help_text = (
                "Opcional: em branco, usa a chave pública divulgada pelo CNJ. Troque se o CNJ publicar uma nova."
            )
        if self.instance.pk and self.instance.chave_hint:
            self.fields["chave"].help_text = f"Atual termina em …{self.instance.chave_hint}. Em branco, mantém a atual."

    def clean(self):
        cleaned = super().clean()
        chave = cleaned.get("chave")
        if self.servico == "autentique" and not chave and not self.instance.tem_chave:
            self.add_error("chave", "Informe o token de API do Autentique.")
        if self.servico == "djen" and not cleaned.get("endereco"):
            self.add_error("endereco", "Informe o endereço do ponto de acesso.")
        if self.servico == "djen" and (cleaned.get("endereco") or "") and not cleaned["endereco"].startswith("https://"):
            self.add_error("endereco", "Use um endereço começando com https://.")
        if chave:
            if any(ch.isspace() for ch in chave) or len(chave) < 8:
                self.add_error("chave", "A chave informada não parece válida.")
            try:
                validate_encryption_key()
            except ImproperlyConfigured as exc:
                self.add_error("chave", str(exc))
        return cleaned

    def save(self, commit=True):
        import secrets

        instance = super().save(commit=False)
        instance.servico = self.servico
        if self.cleaned_data.get("chave"):
            instance.definir_chave(self.cleaned_data["chave"])
        if not instance.webhook_token:
            instance.webhook_token = secrets.token_urlsafe(32)
        if commit:
            instance.save()
        return instance
