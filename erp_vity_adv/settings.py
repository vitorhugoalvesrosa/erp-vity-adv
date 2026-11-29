import os
from pathlib import Path

import logging
from urllib.parse import urlsplit, urlunsplit

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.getenv("SECRET_KEY", "django-insecure-dev-key-change-me")
DEBUG = os.getenv("DEBUG", "False").lower() in {"1", "true", "yes", "on"}

ALLOWED_HOSTS = []
for host in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1,0.0.0.0").split(","):
    value = host.strip()
    if value:
        ALLOWED_HOSTS.append(value)

render_host = os.getenv("RENDER_EXTERNAL_HOSTNAME")
if render_host:
    ALLOWED_HOSTS.append(render_host)

# Multiescritório: cada escritório tem um schema próprio no Postgres, escolhido pelo
# domínio da requisição (escritorio1.seudominio.com.br). ERP_DOMINIO_BASE libera todos
# os subdomínios desse domínio, por exemplo "seudominio.com.br".
ERP_DOMINIO_BASE = os.getenv("ERP_DOMINIO_BASE", "").strip().lstrip(".").lower()
if ERP_DOMINIO_BASE:
    ALLOWED_HOSTS += [ERP_DOMINIO_BASE, f".{ERP_DOMINIO_BASE}"]

# Apps do schema público: cadastro de escritórios e domínios.
SHARED_APPS = [
    "django_tenants",
    "clientes",
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.admin",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "corsheaders",
    "rest_framework",
]

# Apps de cada escritório: todos os dados do ERP, inclusive usuários e permissões.
TENANT_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.admin",
    "django.contrib.sessions",
    "django.contrib.messages",
    "core",
    "crm.apps.CrmConfig",
    "financeiro",
    "produtos",
    "pdv.apps.PdvConfig",
    "juridico.apps.JuridicoConfig",
]

INSTALLED_APPS = SHARED_APPS + [app for app in TENANT_APPS if app not in SHARED_APPS]

TENANT_MODEL = "clientes.Escritorio"
TENANT_DOMAIN_MODEL = "clientes.Dominio"
PUBLIC_SCHEMA_URLCONF = "clientes.public_urls"
DATABASE_ROUTERS = ("django_tenants.routers.TenantSyncRouter",)

MIDDLEWARE = [
    # Precisa ser o primeiro: escolhe o schema do escritório antes de tudo.
    "django_tenants.middleware.main.TenantMainMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "erp_vity_adv.urls"
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.company_profile",
                "crm.context_processors.whatsapp",
            ],
        },
    },
]

WSGI_APPLICATION = "erp_vity_adv.wsgi.application"



def _sem_pooler_do_neon(url):
    """Troca o host "-pooler" do Neon pelo host de conexão direta.

    O pooler do Neon (PgBouncer em modo transação) não preserva o `SET search_path`
    entre transações. Com um schema por escritório, uma consulta poderia rodar no
    schema de outro escritório. Por isso o sistema sempre usa a conexão direta.
    """
    partes = urlsplit(url)
    host = partes.hostname or ""
    if "-pooler." not in host:
        return url
    netloc = partes.netloc.replace(host, host.replace("-pooler.", ".", 1), 1)
    logging.getLogger(__name__).warning(
        "DATABASE_URL usa o pooler do Neon; usando a conexão direta "
        "(necessária para o modo multiescritório)."
    )
    return urlunsplit(partes._replace(netloc=netloc))


DB_ENGINE = "django_tenants.postgresql_backend"

database_url = os.getenv("DATABASE_URL")
if database_url:
    DATABASES = {
        "default": dj_database_url.parse(
            _sem_pooler_do_neon(database_url),
            engine=DB_ENGINE,
            conn_max_age=600,
            conn_health_checks=True,
            ssl_require=not DEBUG,
        )
    }
    DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = True
elif not DEBUG:
    raise ImproperlyConfigured(
        "DATABASE_URL must be configured when DEBUG is disabled."
    )
else:
    DATABASES = {
        "default": {
            "ENGINE": DB_ENGINE,
            "NAME": os.getenv("DB_NAME", "erp_vity_adv"),
            "USER": os.getenv("DB_USER", "postgres"),
            "PASSWORD": os.getenv("DB_PASSWORD", "postgres"),
            "HOST": os.getenv("DB_HOST", "localhost"),
            "PORT": os.getenv("DB_PORT", "5432"),
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": (
            "whitenoise.storage.CompressedManifestStaticFilesStorage"
            if not DEBUG
            else "django.contrib.staticfiles.storage.StaticFilesStorage"
        ),
    },
}
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
FILE_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        "core.permissions.RoleModelPermissions",
    ],
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.FormParser",
        "rest_framework.parsers.MultiPartParser",
    ],
}

CORS_ALLOWED_ORIGINS = []
for origin in os.getenv(
    "CORS_ALLOWED_ORIGINS",
    "http://localhost:3000,http://127.0.0.1:3000",
).split(","):
    value = origin.strip()
    if value:
        CORS_ALLOWED_ORIGINS.append(value)

frontend_url = os.getenv("FRONTEND_URL")
if frontend_url:
    CORS_ALLOWED_ORIGINS.append(frontend_url.strip())

CORS_ALLOW_CREDENTIALS = True

CSRF_TRUSTED_ORIGINS = []
for origin in os.getenv(
    "CSRF_TRUSTED_ORIGINS",
    "http://localhost:3000,http://127.0.0.1:3000",
).split(","):
    value = origin.strip()
    if value:
        CSRF_TRUSTED_ORIGINS.append(value)

if frontend_url:
    CSRF_TRUSTED_ORIGINS.append(frontend_url.strip())

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = os.getenv("SECURE_SSL_REDIRECT", "False").lower() in {"1", "true", "yes", "on"}
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG

EMAIL_BACKEND = "core.mail_backend.ConfiguredSMTPEmailBackend"
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True").lower() in {"1", "true", "yes", "on"}
EMAIL_USE_SSL = os.getenv("EMAIL_USE_SSL", "False").lower() in {"1", "true", "yes", "on"}
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "10"))
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", EMAIL_HOST_USER)
CONFIG_ENCRYPTION_KEY = os.getenv("CONFIG_ENCRYPTION_KEY", "")

# DJEN (publicações do CNJ). A API só atende acessos do Brasil: fora dele, aponte para um
# ponto de acesso no Brasil (deploy/djen-proxy/) e informe o token combinado.
DJEN_BASE_URL = os.getenv("DJEN_BASE_URL", "")
DJEN_PROXY_TOKEN = os.getenv("DJEN_PROXY_TOKEN", "")

# WhatsApp Cloud API e IA do primeiro atendimento
WHATSAPP_PHONE_ID = os.getenv("WHATSAPP_PHONE_ID", "")
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")
WHATSAPP_BUSINESS_ACCOUNT_ID = os.getenv("WHATSAPP_BUSINESS_ACCOUNT_ID", "")
WHATSAPP_GRAPH_VERSION = os.getenv("WHATSAPP_GRAPH_VERSION", "v23.0")
AI_API_URL = os.getenv("AI_API_URL", "")
AI_API_KEY = os.getenv("AI_API_KEY", "")
AI_MODEL = os.getenv("AI_MODEL", "gpt-4o-mini")
DATAJUD_API_KEY = os.getenv("DATAJUD_API_KEY", "")

if EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise ValueError("Configure apenas um entre EMAIL_USE_TLS e EMAIL_USE_SSL.")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Cache e arquivos enviados separados por escritório.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "KEY_FUNCTION": "django_tenants.cache.make_key",
        "REVERSE_KEY_FUNCTION": "django_tenants.cache.reverse_key",
    }
}
STORAGES["default"]["BACKEND"] = "django_tenants.files.storage.TenantFileSystemStorage"

TEST_RUNNER = "clientes.test_runner.EscritorioTestRunner"
# Ambiente: "producao" (padrão) ou "dev". O DEV recebe as mudanças primeiro; só depois
# de testadas elas vão para a produção, que atende todos os escritórios.
ERP_AMBIENTE = os.getenv("ERP_AMBIENTE", "producao").strip().lower()
AMBIENTE_DEV = ERP_AMBIENTE == "dev"
# No DEV, e-mails e mensagens de WhatsApp não saem para clientes reais: os e-mails vão
# para o log e o envio pelo WhatsApp é bloqueado. ERP_DEV_PERMITIR_ENVIOS=true libera.
DEV_PERMITIR_ENVIOS = os.getenv("ERP_DEV_PERMITIR_ENVIOS", "False").lower() in {"1", "true", "yes", "on"}
if AMBIENTE_DEV and not DEV_PERMITIR_ENVIOS:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# Erros vão para o console: no Render aparecem em Logs (sem isso, o 500 não deixa rastro).
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"simples": {"format": "%(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "simples"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
    },
}
