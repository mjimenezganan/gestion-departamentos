import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .url_publica import descomponer_url_publica

ROOT = Path(__file__).resolve().parents[2]
ENVIRONMENT = os.getenv("DLSIIS_ENV", "development")
DEVELOPMENT = ENVIRONMENT == "development"
DEBUG = DEVELOPMENT and os.getenv("DLSIIS_DEBUG", "1") == "1"
SECRET_KEY = os.getenv("DLSIIS_SECRET_KEY", "development-only-dlsiis" if DEVELOPMENT else "")
BASE_URL = os.getenv("DLSIIS_BASE_URL", "http://localhost:8000" if DEVELOPMENT else "").rstrip("/")
try:
    base = descomponer_url_publica(BASE_URL)
except ValueError as error:
    raise ImproperlyConfigured("DLSIIS_BASE_URL debe ser la URL pública de la aplicación.") from error
if not DEVELOPMENT and (len(SECRET_KEY) < 50 or base.scheme != "https" or not base.hostname):
    raise ImproperlyConfigured("Configura una clave DLSIIS_SECRET_KEY de al menos 50 caracteres y DLSIIS_BASE_URL con HTTPS.")
FORCE_SCRIPT_NAME = base.path or None
ALLOWED_HOSTS = [base.hostname] if base.hostname else []
if DEVELOPMENT:
    ALLOWED_HOSTS += ["localhost", "127.0.0.1", "testserver"]

ROOT_URLCONF = "gestion.urls"
WSGI_APPLICATION = "gestion.wsgi.application"
INSTALLED_APPS = [
    "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
    "django.contrib.messages", "django.contrib.staticfiles", "personas",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "gestion.middleware.politica_navegador",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "gestion.middleware.permisos_de_sesion",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request", "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "personas.cursos.contexto_cursos",
        "personas.configuracion_general.contexto_departamento",
    ]},
}]

if os.getenv("DLSIIS_MYSQL_HOST"):
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.mysql",
        "HOST": os.environ["DLSIIS_MYSQL_HOST"],
        "PORT": os.getenv("DLSIIS_MYSQL_PORT", "3306"),
        "NAME": os.environ["DLSIIS_MYSQL_DATABASE"],
        "USER": os.environ["DLSIIS_MYSQL_USER"],
        "PASSWORD": os.environ["DLSIIS_MYSQL_PASSWORD"],
        "OPTIONS": {"charset": "utf8mb4"},
        "TEST": {"NAME": os.getenv("DLSIIS_MYSQL_TEST_DATABASE")},
    }}
elif DEVELOPMENT:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ROOT / "private" / "desarrollo.sqlite3",
    }}
else:
    raise ImproperlyConfigured("Configura la base MySQL para este entorno.")

AUTH_USER_MODEL = "personas.Persona"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 14}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
SESSION_COOKIE_AGE = 7 * 24 * 60 * 60
SESSION_COOKIE_SECURE = not DEVELOPMENT
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = not DEVELOPMENT
if FORCE_SCRIPT_NAME:
    SESSION_COOKIE_NAME = "dlsiis_sessionid"
    CSRF_COOKIE_NAME = "dlsiis_csrftoken"
    SESSION_COOKIE_PATH = CSRF_COOKIE_PATH = f"{FORCE_SCRIPT_NAME}/"
SECURE_SSL_REDIRECT = not DEVELOPMENT
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
if os.getenv("DLSIIS_BEHIND_HTTPS_PROXY") == "1":
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
LOGIN_URL = "acceso"
LANGUAGE_CODE = "es"
TIME_ZONE = "Europe/Madrid"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = f"{base.path}/static/"
STATIC_ROOT = ROOT / "staticfiles"
STATICFILES_DIRS = [("logo", ROOT / "logo" / "svg")]
BACKUP_ROOT = ROOT / "backup"
# La prueba SQLite funciona sin un proceso de correo ni conexiones SMTP.
MAIL_CAPTURE_DIR = None
if (DEVELOPMENT and DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"
        and base.hostname in {"localhost", "127.0.0.1"} and not os.getenv("DLSIIS_MAIL_URL")):
    MAIL_CAPTURE_DIR = ROOT / "private" / "correo-previa" / "capturas"
MAIL_SERVICE_URL = os.getenv("DLSIIS_MAIL_URL", "http://127.0.0.1:8765/acceso")
MAIL_SERVICE_KEY = os.getenv("DLSIIS_MAIL_KEY", "development-mail-only" if DEVELOPMENT else "")
if not DEVELOPMENT and len(MAIL_SERVICE_KEY) < 32:
    raise ImproperlyConfigured("Configura DLSIIS_MAIL_KEY con al menos 32 caracteres.")
DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024
