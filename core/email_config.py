import smtplib
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import get_connection

from clientes.tenancy import usa_configuracao_do_ambiente
from core.models import SMTPConfiguration
from core.secure_storage import decrypt_text


@dataclass(frozen=True)
class SMTPSettings:
    host: str
    port: int
    username: str
    password: str
    from_email: str
    use_tls: bool
    use_ssl: bool
    timeout: int

    @property
    def is_configured(self):
        return bool(
            self.host
            and self.port
            and self.username
            and self.password
            and self.from_email
        )


def get_smtp_settings():
    configuration = SMTPConfiguration.objects.filter(is_active=True).first()
    if configuration:
        return SMTPSettings(
            host=configuration.host,
            port=configuration.port,
            username=configuration.username,
            password=(
                decrypt_text(configuration.password_encrypted)
                if configuration.password_encrypted
                else ""
            ),
            from_email=configuration.from_email,
            use_tls=configuration.use_tls,
            use_ssl=configuration.use_ssl,
            timeout=configuration.timeout,
        )

    if not usa_configuracao_do_ambiente():
        # Escritório sem SMTP próprio: não envia pelo SMTP do escritório inicial.
        return SMTPSettings(
            host="",
            port=settings.EMAIL_PORT,
            username="",
            password="",
            from_email="",
            use_tls=settings.EMAIL_USE_TLS,
            use_ssl=settings.EMAIL_USE_SSL,
            timeout=settings.EMAIL_TIMEOUT,
        )
    return SMTPSettings(
        host=settings.EMAIL_HOST,
        port=settings.EMAIL_PORT,
        username=settings.EMAIL_HOST_USER,
        password=settings.EMAIL_HOST_PASSWORD,
        from_email=settings.DEFAULT_FROM_EMAIL,
        use_tls=settings.EMAIL_USE_TLS,
        use_ssl=settings.EMAIL_USE_SSL,
        timeout=settings.EMAIL_TIMEOUT,
    )


def test_smtp_configuration(configuration):
    """Abre e fecha uma conexão autenticada. Retorna (ok, mensagem)."""
    if not configuration.password_encrypted:
        return False, "SMTP incompleto. Configure servidor, usuário, senha e remetente."
    try:
        password = decrypt_text(configuration.password_encrypted)
    except ImproperlyConfigured as exc:
        return False, str(exc)
    connection = get_connection(
        backend="django.core.mail.backends.smtp.EmailBackend",
        host=configuration.host,
        port=configuration.port,
        username=configuration.username,
        password=password,
        use_tls=configuration.use_tls,
        use_ssl=configuration.use_ssl,
        timeout=configuration.timeout,
    )
    try:
        opened = connection.open()
    except (OSError, smtplib.SMTPException) as exc:
        return False, f"Falha ao autenticar no servidor SMTP: {exc}"
    if not opened:
        return False, "Não foi possível abrir a conexão SMTP."
    connection.close()
    return True, "Autenticação SMTP concluída com sucesso."
