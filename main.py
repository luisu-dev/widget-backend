import os, uuid, time, asyncio, json, logging, re, secrets, hashlib, base64
from html import escape as html_escape
from collections import OrderedDict
from typing import Optional, Dict, Any, List
from datetime import datetime, timedelta, timezone
from fastapi import FastAPI, HTTPException, Request, Header, Depends, Query, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.responses import StreamingResponse, Response
from dotenv import load_dotenv
from pydantic import BaseModel, Field, EmailStr
from openai import OpenAI, OpenAIError
from sqlalchemy.ext.asyncio import create_async_engine, AsyncEngine
from sqlalchemy import text
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse, quote_plus, quote
from zoneinfo import ZoneInfo
import csv, io
from twilio.rest import Client as TwilioClient
from twilio.twiml.messaging_response import MessagingResponse
from twilio.request_validator import RequestValidator
import httpx
import jwt
import hmac, hashlib
import stripe
from io import BytesIO
import qrcode
from fastapi.responses import StreamingResponse
import mimetypes
import resend
from plan_entitlements import normalize_plan_key, get_plan_definition, get_limit



# ── Setup ──────────────────────────────────────────────────────────────
load_dotenv()
_log_level = getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO)
logging.basicConfig(level=_log_level)
log = logging.getLogger("zia")
log.setLevel(_log_level)

app = FastAPI(title="ZIA Backend", version="1.1")
client = OpenAI()  # usa OPENAI_API_KEY del entorno

# Ensure correct MIME types for static assets on some platforms
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")

# ── Config ─────────────────────────────────────────────────────────────
# ── Config ─────────────────────────────────────────────────────────────
def as_bool(val: Optional[str], default: bool = False) -> bool:
    if val is None:
        return default
    return str(val).strip().lower() in ("1", "true", "yes", "y", "on")


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    raw = raw.strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        log.warning(f"[config] {name} inválido='{raw}', usando {default}")
        return default


def _pbkdf2(password: str, salt: bytes) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return base64.urlsafe_b64encode(dk).decode("utf-8")


def hash_password(password: str, salt: Optional[str] = None) -> str:
    if not password:
        raise ValueError("password vacío")
    if salt is None:
        salt_bytes = secrets.token_bytes(16)
        salt_str = base64.urlsafe_b64encode(salt_bytes).decode("utf-8")
    else:
        salt_str = salt
        salt_bytes = base64.urlsafe_b64decode(salt.encode("utf-8"))
    hashed = _pbkdf2(password, salt_bytes)
    return f"{salt_str}:{hashed}"


def verify_password(password: str, stored: str) -> bool:
    if not stored or ":" not in stored:
        return False
    salt_str, hashed = stored.split(":", 1)
    try:
        salt_bytes = base64.urlsafe_b64decode(salt_str.encode("utf-8"))
    except Exception:
        return False
    calc = _pbkdf2(password, salt_bytes)
    return secrets.compare_digest(calc, hashed)


def create_access_token(user_id: int, tenant_slug: str, ttl_minutes: Optional[int] = None) -> str:
    if not AUTH_SECRET:
        raise RuntimeError("AUTH_SECRET no configurado")
    ttl = ttl_minutes if ttl_minutes is not None else AUTH_TOKEN_TTL_MINUTES
    exp = datetime.now(timezone.utc) + timedelta(minutes=max(5, ttl))
    payload = {
        "sub": str(user_id),
        "tenant": tenant_slug,
        "exp": exp,
    }
    return jwt.encode(payload, AUTH_SECRET, algorithm="HS256")


def decode_access_token(token: str) -> dict:
    if not AUTH_SECRET:
        raise RuntimeError("AUTH_SECRET no configurado")
    try:
        payload = jwt.decode(token, AUTH_SECRET, algorithms=["HS256"])
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expirado")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Token inválido")

ALLOWED_ORIGINS = os.getenv(
    "ALLOWED_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173"
).split(",")
ALLOWED_ORIGIN_REGEX = (os.getenv("ALLOWED_ORIGIN_REGEX", "") or "").strip()

DATABASE_URL   = os.getenv("DATABASE_URL", "")
DB_DRIVER      = (os.getenv("DB_DRIVER", "asyncpg") or "").strip().lower()  # 'asyncpg' | 'psycopg'
USE_MOCK       = as_bool(os.getenv("USE_MOCK"), False)
OPENAI_MODEL   = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
RATE_LIMIT     = env_int("RATE_LIMIT", 20)
RATE_WINDOW_SECONDS = env_int("RATE_WINDOW_SECONDS", 10)
ADMIN_KEY      = os.getenv("ADMIN_KEY", "")
PROXY_IP_HEADER = os.getenv("PROXY_IP_HEADER", "").lower()
AUTH_SECRET    = os.getenv("AUTH_SECRET", "").strip()
AUTH_TOKEN_TTL_MINUTES = env_int("AUTH_TOKEN_TTL", 60)
PASSWORD_RESET_TOKEN_TTL_MINUTES = env_int("PASSWORD_RESET_TOKEN_TTL", 60)
ACIDIA_ADMIN_EMAILS = {e.strip().lower() for e in os.getenv("ACIDIA_ADMIN_EMAILS", "").split(",") if e.strip()}
FRONTEND_BASE_URL = (os.getenv("FRONTEND_URL", "http://localhost:5173") or "http://localhost:5173").strip().rstrip("/")

TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN  = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_WHATSAPP_FROM = os.getenv("TWILIO_WHATSAPP_FROM", "")
TWILIO_SMS_FROM       = os.getenv("TWILIO_SMS_FROM", "")
TWILIO_VALIDATE_SIGNATURE = as_bool(os.getenv("TWILIO_VALIDATE_SIGNATURE"), True)

# Resend (Email Service)
SHOPIFY_CLIENT_ID     = os.getenv("SHOPIFY_CLIENT_ID", "").strip()
SHOPIFY_CLIENT_SECRET = os.getenv("SHOPIFY_CLIENT_SECRET", "").strip()
MERCADOLIBRE_CLIENT_ID = os.getenv("MERCADOLIBRE_CLIENT_ID", "").strip()
MERCADOLIBRE_CLIENT_SECRET = os.getenv("MERCADOLIBRE_CLIENT_SECRET", "").strip()
MERCADOLIBRE_REDIRECT_URI = os.getenv("MERCADOLIBRE_REDIRECT_URI", "").strip()

RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
if RESEND_API_KEY:
    resend.api_key = RESEND_API_KEY
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "info@acidia.app").strip()
RESEND_FROM_EMAIL = os.getenv("RESEND_FROM_EMAIL", "").strip()

# ← NUEVO: evita NameError en el webhook
META_DRY_RUN = as_bool(os.getenv("META_DRY_RUN"), False)
META_DEFAULT_TENANT = os.getenv("META_DEFAULT_TENANT", "").strip()
META_SEEN_TTL = env_int("META_SEEN_TTL_SECONDS", 300)
META_SEEN_MAX = env_int("META_SEEN_MAX", 500)
#stripe keys 
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")
SITE_URL = os.getenv("SITE_URL", FRONTEND_BASE_URL).strip().rstrip("/")
META_GRAPH_API_VERSION = (os.getenv("META_GRAPH_API_VERSION", "v27.0") or "v27.0").strip()
META_WHATSAPP_GRAPH = f"https://graph.facebook.com/{META_GRAPH_API_VERSION}"
GRAPH = "https://graph.facebook.com/v20.0"
META_WHATSAPP_CONFIG_ID = os.getenv("META_WHATSAPP_CONFIG_ID", "").strip()
META_WHATSAPP_EMBEDDED_SIGNUP_VERSION = (os.getenv("META_WHATSAPP_EMBEDDED_SIGNUP_VERSION", "v5") or "v5").strip()
INSTAGRAM_GRAPH = "https://graph.instagram.com"
GOOGLE_CALENDAR_DEFAULT_ID = os.getenv("GOOGLE_CALENDAR_DEFAULT_ID", "").strip()
GOOGLE_CALENDAR_DEFAULT_TZ = os.getenv("GOOGLE_CALENDAR_DEFAULT_TZ", "America/Mexico_City").strip() or "America/Mexico_City"
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "").strip()
GOOGLE_OAUTH_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/userinfo.email",
]

stripe.api_key = STRIPE_SECRET_KEY

# ── Constantes de la aplicación ───────────────────────────────────────────
MAX_TEXT_LENGTH = 2000  # Longitud máxima de texto en respuestas
MAX_MESSAGE_CONTENT_LENGTH = 4000  # Longitud máxima de contenido de mensaje en DB
CATALOG_MAX_ITEMS = 14  # Máximo de productos en catálogo
CATALOG_MAX_DESC_LENGTH = 120  # Máximo de caracteres en descripción de producto
CHAT_MAX_HISTORY_PAIRS = 8  # Máximo de pares de mensajes en historial de chat
OPENAI_RETRY_DELAY = 0.7  # Segundos de espera entre reintentos de OpenAI
CATALOG_FETCH_TIMEOUT = 6  # Timeout en segundos para fetch de catálogo
DB_CONNECT_TIMEOUT = 5  # Timeout en segundos para conexión a DB
GOOGLE_TOKEN_REFRESH_BUFFER_SECONDS = 120

BOOKING_FIELD_DEFS = {
    "name": {"label": "Nombre completo", "question": "¿Cuál es tu nombre completo?"},
    "email": {"label": "Correo electrónico", "question": "¿Cuál es tu correo electrónico?"},
    "whatsapp": {"label": "WhatsApp", "question": "¿Cuál es tu número de WhatsApp con lada?"},
    "phone": {"label": "Teléfono", "question": "¿Cuál es tu teléfono de contacto con lada?"},
    "company": {"label": "Empresa", "question": "¿Cuál es el nombre de tu empresa?"},
    "service": {"label": "Servicio de interés", "question": "¿Qué servicio te interesa agendar?"},
    "notes": {"label": "Notas", "question": "¿Algún detalle adicional para la cita?"},
    "date": {"label": "Fecha", "question": "¿Qué fecha prefieres? (YYYY-MM-DD o DD/MM/YYYY)"},
    "time": {"label": "Hora", "question": "¿Qué hora prefieres? (HH:MM, formato 24h)"},
}
BOOKING_DEFAULT_FIELDS = ["name", "email", "service", "date", "time"]
GOOGLE_ACCESS_TOKEN_CACHE: Dict[str, Any] = {"token": "", "exp": 0}

ZIA_SYSTEM_PROMPT = (
    "Eres el asistente de {brand}. "
    "Objetivo: resolver dudas frecuentes, sugerir soluciones y guiar al usuario a la siguiente acción. "
    "Tono: cálido y directo. Español por defecto; si el usuario cambia de idioma, adáptate. "
    "Políticas: no inventes precios ni promesas; si faltan datos, dilo y ofrece agendar demo o cotización. "
    "No pidas datos sensibles; para contacto, solo nombre y email o WhatsApp cuando el usuario acepte. "
    "Interpreta con base en los últimos 5 pasos de la conversación. "
    "Acciones (menciónalas cuando encajen): • Agendar demo • Cotizar proyecto • Automatizar WhatsApp/Meta • Hablar por WhatsApp. "
    "Reglas de contacto: No prometas seguimiento proactivo; pide que la persona inicie el contacto por WhatsApp o propón agenda. "
    "Si el usuario expresa intención de comprar/suscribirse, ofrece enlace de pago directo (Stripe Checkout) y confirma."
)


# ── CORS ───────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in ALLOWED_ORIGINS if o.strip()],
    allow_origin_regex=ALLOWED_ORIGIN_REGEX or None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Static assets for the embeddable widget - with custom MIME types
@app.get("/widget/{file_path:path}")
async def serve_widget_file(file_path: str):
    """Serve widget static files with correct MIME types"""
    from pathlib import Path
    import os

    # Use absolute path relative to main.py location
    base_dir = Path(__file__).parent
    widget_dir = base_dir / "public" / "widget"
    file_full_path = widget_dir / file_path

    # Security: prevent directory traversal
    try:
        file_full_path = file_full_path.resolve()
        widget_dir = widget_dir.resolve()

        # Debug logging
        log.info(f"[widget] Requested: {file_path}")
        log.info(f"[widget] Base dir: {base_dir}")
        log.info(f"[widget] Widget dir: {widget_dir}")
        log.info(f"[widget] Full path: {file_full_path}")
        log.info(f"[widget] Exists: {file_full_path.is_file()}")

        if not str(file_full_path).startswith(str(widget_dir)):
            log.warning(f"[widget] Directory traversal attempt: {file_path}")
            raise HTTPException(403, "Access denied")
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"[widget] Path resolution error: {e}")
        raise HTTPException(403, "Access denied")

    if not file_full_path.is_file():
        log.warning(f"[widget] File not found: {file_full_path}")
        raise HTTPException(404, "File not found")

    # Determine MIME type
    ext = file_full_path.suffix.lower()
    mime_types_map = {
        '.js': 'application/javascript',
        '.mjs': 'application/javascript',
        '.css': 'text/css',
        '.svg': 'image/svg+xml',
        '.png': 'image/png',
        '.jpg': 'image/jpeg',
        '.jpeg': 'image/jpeg',
        '.gif': 'image/gif',
        '.woff': 'font/woff',
        '.woff2': 'font/woff2',
    }
    content_type = mime_types_map.get(ext, 'application/octet-stream')

    # Read and serve file
    with open(file_full_path, 'rb') as f:
        content = f.read()

    # Ensure correct Content-Type header
    response_headers = {
        'Cache-Control': 'public, max-age=31536000',
        'X-Content-Type-Options': 'nosniff',
        'Content-Type': content_type,  # Explicitly set Content-Type
    }

    return Response(
        content=content,
        media_type=content_type,
        headers=response_headers
    )

# Admin dashboard frontend (React/Vue/etc compilado)
try:
    app.mount("/admin", StaticFiles(directory="public/admin", html=True), name="admin")
except Exception as _e:
    # En desarrollo puede no existir todavía
    pass

# ── Auth util ──────────────────────────────────────────────────────────
async def require_admin(x_api_key: str = Header(default="")):
    if not ADMIN_KEY or x_api_key != ADMIN_KEY:
        raise HTTPException(status_code=401, detail="Unauthorized")


async def require_user(request: Request) -> dict:
    auth_header = request.headers.get("Authorization", "")
    token = ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Missing authorization")
    payload = decode_access_token(token)
    user = await fetch_user_by_id(int(payload.get("sub", 0)))
    if not user or user.get("tenant_slug") != payload.get("tenant"):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if user.get("must_change_password") and request.url.path != "/auth/change-password":
        raise HTTPException(status_code=403, detail={"code": "password_change_required", "message": "Debes cambiar tu contraseña antes de continuar."})
    tenant = await fetch_tenant(user["tenant_slug"])
    if tenant:
        tenant_fb_user_id = (tenant.get("settings") or {}).get("fb_user_id")
        if tenant_fb_user_id:
            user["fb_user_id"] = tenant_fb_user_id
    request.state.user = user
    return user



def require_feature(feature: str):
    """Authorize a tenant feature from its assigned plan; unknown plans fail closed."""
    async def _check(current: dict = Depends(require_user)):
        tenant = await fetch_tenant(current["tenant_slug"])
        if not tenant:
            raise HTTPException(404, "Tenant no encontrado")
        settings = tenant.get("settings") or {}
        plan_key = settings.get("plan_key") or "starter_web"
        from plan_entitlements import has_feature
        if not has_feature(plan_key, feature):
            raise HTTPException(403, {
                "code": "plan_feature_not_included",
                "feature": feature,
                "plan": plan_key,
                "message": "Esta función no está incluida en tu paquete. Contacta a AcidIA para actualizar tu plan."
            })
        return current
    return _check

# ── Network helpers ────────────────────────────────────────────────────
def get_client_ip(request: Request) -> str:
    if PROXY_IP_HEADER and PROXY_IP_HEADER in request.headers:
        return request.headers[PROXY_IP_HEADER].split(",")[0].strip()
    return request.client.host

def sse_event(data: str, event: Optional[str] = None) -> str:
    if event:
        return f"event: {event}\ndata: {data}\n\n"
    return f"data: {data}\n\n"

# ── Rate limit (en memoria) ────────────────────────────────────────────
RATELIMIT: Dict[str, list[float]] = {}
def is_rate_limited(key: str, limit: int = RATE_LIMIT, window: int = RATE_WINDOW_SECONDS) -> bool:
    now = time.time()
    bucket = [ts for ts in RATELIMIT.get(key, []) if ts > now - window]
    if len(bucket) >= limit:
        RATELIMIT[key] = bucket
        return True
    bucket.append(now)
    if bucket:
        RATELIMIT[key] = bucket
    else:
        RATELIMIT.pop(key, None)
    return False

# ── Token rough count (opcional) ───────────────────────────────────────
def rough_token_count(text: str) -> int:
    if not text:
        return 0
    return max(1, len(text) // 4)

def _usage_period_start(now: Optional[datetime] = None) -> datetime:
    current = now or datetime.now(timezone.utc)
    return datetime(current.year, current.month, 1, tzinfo=timezone.utc)


async def get_tenant_usage(tenant_slug: str) -> dict:
    period_start = _usage_period_start()
    if not tenant_slug:
        return {"period_start": period_start, "input_tokens": 0, "output_tokens": 0, "whatsapp_utility_messages": 0}
    if not db_engine:
        raise HTTPException(status_code=503, detail={"code": "usage_storage_unavailable", "message": "El control de consumo no está disponible temporalmente."})
    async with db_engine.connect() as conn:
        row = (await conn.execute(text("""
            SELECT input_tokens, output_tokens, whatsapp_utility_messages
            FROM tenant_usage_monthly
            WHERE tenant_slug = :tenant AND period_start = :period_start
        """), {"tenant": tenant_slug, "period_start": period_start})).first()
    return {
        "period_start": period_start,
        "input_tokens": int(row.input_tokens) if row else 0,
        "output_tokens": int(row.output_tokens) if row else 0,
        "whatsapp_utility_messages": int(row.whatsapp_utility_messages) if row else 0,
    }


async def ensure_token_budget(tenant_slug: str, messages: list[dict]) -> dict:
    """Atomically reserve monthly input/output capacity before calling the model."""
    if not tenant_slug:
        return {"period_start": _usage_period_start(), "estimated_input": 0, "reserved_output": 4096, "max_output_tokens": 4096}
    if not db_engine:
        raise HTTPException(status_code=503, detail={"code": "usage_storage_unavailable", "message": "No podemos validar tu límite mensual en este momento. Intenta más tarde."})
    tenant = await fetch_tenant(tenant_slug)
    settings = (tenant or {}).get("settings") or {}
    plan_key = settings.get("plan_key") or "starter_web"
    input_limit = get_limit(plan_key, "tokens_input_monthly")
    output_limit = get_limit(plan_key, "tokens_output_monthly")
    total_limit = get_limit(plan_key, "tokens_total_monthly")
    raw_estimate = sum(rough_token_count(str(message.get("content") or "")) for message in messages)
    estimated_input = max(1, int(raw_estimate * 1.2))
    period_start = _usage_period_start()
    async with db_engine.begin() as conn:
        await conn.execute(text("""
            INSERT INTO tenant_usage_monthly (tenant_slug, period_start)
            VALUES (:tenant, :period_start)
            ON CONFLICT (tenant_slug, period_start) DO NOTHING
        """), {"tenant": tenant_slug, "period_start": period_start})
        row = (await conn.execute(text("""
            SELECT input_tokens, output_tokens, reserved_input_tokens, reserved_output_tokens
            FROM tenant_usage_monthly
            WHERE tenant_slug = :tenant AND period_start = :period_start
            FOR UPDATE
        """), {"tenant": tenant_slug, "period_start": period_start})).first()
        used_input = int(row.input_tokens or 0)
        used_output = int(row.output_tokens or 0)
        reserved_input = int(row.reserved_input_tokens or 0)
        reserved_output = int(row.reserved_output_tokens or 0)
        if (used_input + reserved_input + estimated_input > input_limit
                or used_output + reserved_output >= output_limit
                or used_input + used_output + reserved_input + reserved_output + estimated_input >= total_limit):
            raise HTTPException(status_code=429, detail={
                "code": "monthly_token_quota_exceeded",
                "message": "Tu paquete alcanzó su límite mensual de tokens. El uso se restablece en el siguiente periodo.",
                "usage": {"input_tokens": used_input, "output_tokens": used_output},
            })
        max_output = min(
            4096,
            output_limit - used_output - reserved_output,
            total_limit - used_input - used_output - reserved_input - reserved_output - estimated_input,
        )
        if max_output <= 0:
            raise HTTPException(status_code=429, detail={"code": "monthly_token_quota_exceeded", "message": "Tu paquete alcanzó su límite mensual de tokens."})
        await conn.execute(text("""
            UPDATE tenant_usage_monthly
            SET reserved_input_tokens = reserved_input_tokens + :input_reservation,
                reserved_output_tokens = reserved_output_tokens + :output_reservation,
                updated_at = NOW()
            WHERE tenant_slug = :tenant AND period_start = :period_start
        """), {
            "tenant": tenant_slug,
            "period_start": period_start,
            "input_reservation": estimated_input,
            "output_reservation": max_output,
        })
    return {
        "period_start": period_start,
        "estimated_input": estimated_input,
        "reserved_output": max_output,
        "max_output_tokens": max_output,
    }


async def settle_token_budget(tenant_slug: str, reservation: dict, input_tokens: int, output_tokens: int) -> None:
    if not tenant_slug:
        return
    if not db_engine:
        raise HTTPException(status_code=503, detail={"code": "usage_storage_unavailable", "message": "No podemos registrar el consumo de tu paquete en este momento."})
    async with db_engine.begin() as conn:
        await conn.execute(text("""
            UPDATE tenant_usage_monthly
            SET input_tokens = input_tokens + :actual_input,
                output_tokens = output_tokens + :actual_output,
                reserved_input_tokens = GREATEST(0, reserved_input_tokens - :reserved_input),
                reserved_output_tokens = GREATEST(0, reserved_output_tokens - :reserved_output),
                updated_at = NOW()
            WHERE tenant_slug = :tenant AND period_start = :period_start
        """), {
            "tenant": tenant_slug,
            "period_start": reservation["period_start"],
            "actual_input": max(0, int(input_tokens or 0)),
            "actual_output": max(0, int(output_tokens or 0)),
            "reserved_input": int(reservation.get("estimated_input", 0)),
            "reserved_output": int(reservation.get("reserved_output", 0)),
        })


async def record_token_usage(tenant_slug: str, input_tokens: int, output_tokens: int) -> None:
    if not tenant_slug or (input_tokens <= 0 and output_tokens <= 0):
        return
    if not db_engine:
        raise HTTPException(status_code=503, detail={"code": "usage_storage_unavailable", "message": "No podemos registrar el consumo de tu paquete en este momento."})
    period_start = _usage_period_start()
    async with db_engine.begin() as conn:
        await conn.execute(text("""
            INSERT INTO tenant_usage_monthly
                (tenant_slug, period_start, input_tokens, output_tokens, updated_at)
            VALUES (:tenant, :period_start, :input_tokens, :output_tokens, NOW())
            ON CONFLICT (tenant_slug, period_start) DO UPDATE SET
                input_tokens = tenant_usage_monthly.input_tokens + EXCLUDED.input_tokens,
                output_tokens = tenant_usage_monthly.output_tokens + EXCLUDED.output_tokens,
                updated_at = NOW()
        """), {
            "tenant": tenant_slug,
            "period_start": period_start,
            "input_tokens": max(0, int(input_tokens or 0)),
            "output_tokens": max(0, int(output_tokens or 0)),
        })

async def reserve_utility_message(tenant_slug: str) -> None:
    if not tenant_slug:
        return
    if not db_engine:
        raise HTTPException(status_code=503, detail={"code": "usage_storage_unavailable", "message": "No podemos validar tus mensajes Utility en este momento."})
    tenant = await fetch_tenant(tenant_slug)
    plan_key = ((tenant or {}).get("settings") or {}).get("plan_key") or "starter_web"
    limit = get_limit(plan_key, "whatsapp_utility_monthly")
    period_start = _usage_period_start()
    async with db_engine.begin() as conn:
        result = await conn.execute(text("""
            INSERT INTO tenant_usage_monthly
                (tenant_slug, period_start, whatsapp_utility_messages, updated_at)
            VALUES (:tenant, :period_start, 1, NOW())
            ON CONFLICT (tenant_slug, period_start) DO UPDATE SET
                whatsapp_utility_messages = tenant_usage_monthly.whatsapp_utility_messages + 1,
                updated_at = NOW()
            WHERE tenant_usage_monthly.whatsapp_utility_messages < :limit
            RETURNING whatsapp_utility_messages
        """), {"tenant": tenant_slug, "period_start": period_start, "limit": limit})
        if not result.fetchone():
            raise HTTPException(status_code=429, detail={
                "code": "monthly_whatsapp_utility_quota_exceeded",
                "message": "Tu paquete alcanzó su límite mensual de mensajes Utility de WhatsApp."
            })


async def release_utility_message(tenant_slug: str) -> None:
    if not db_engine or not tenant_slug:
        return
    async with db_engine.begin() as conn:
        await conn.execute(text("""
            UPDATE tenant_usage_monthly
            SET whatsapp_utility_messages = GREATEST(0, whatsapp_utility_messages - 1),
                updated_at = NOW()
            WHERE tenant_slug = :tenant AND period_start = :period_start
        """), {"tenant": tenant_slug, "period_start": _usage_period_start()})


async def tracked_chat_completion(tenant_slug: str, messages: list[dict], timeout: Optional[float] = None):
    reservation = await ensure_token_budget(tenant_slug, messages)
    try:
        request_client = client.with_options(timeout=timeout) if timeout else client
        response = request_client.chat.completions.create(
            model=OPENAI_MODEL,
            messages=messages,
            max_tokens=reservation["max_output_tokens"],
        )
        usage = getattr(response, "usage", None)
        if usage:
            await settle_token_budget(
                tenant_slug, reservation,
                int(getattr(usage, "prompt_tokens", 0) or 0),
                int(getattr(usage, "completion_tokens", 0) or 0),
            )
        else:
            await settle_token_budget(tenant_slug, reservation, reservation["estimated_input"], 0)
        return response
    except Exception:
        await settle_token_budget(tenant_slug, reservation, 0, 0)
        raise


@app.get("/auth/usage")
async def auth_usage(current=Depends(require_user)):
    tenant = await fetch_tenant(current["tenant_slug"])
    settings = (tenant or {}).get("settings") or {}
    plan_key = settings.get("plan_key") or "starter_web"
    definition = get_plan_definition(plan_key) or get_plan_definition("starter_web")
    usage = await get_tenant_usage(current["tenant_slug"])
    limits = definition["limits"]
    return {
        "plan": plan_key,
        "period_start": usage["period_start"].isoformat(),
        "period_end": (usage["period_start"] + timedelta(days=32)).replace(day=1).isoformat(),
        "usage": usage,
        "limits": limits,
    }

# ── Utils de contacto ──────────────────────────────────────────────────
def clean_phone_for_wa(phone: Optional[str]) -> Optional[str]:
    if not phone:
        return None
    digits = "".join(ch for ch in phone if ch.isdigit())
    return digits or None


def tenant_whatsapp_url(tenant: Optional[dict], prefill: Optional[str] = None) -> Optional[str]:
    s = (tenant or {}).get("settings", {}) or {}
    candidates = [
        (tenant or {}).get("whatsapp"),
        s.get("whatsapp_number"),
        s.get("whatsapp"),
    ]
    for candidate in candidates:
        num = clean_phone_for_wa(candidate)
        if num:
            if prefill:
                return f"https://wa.me/{num}?text={quote_plus(prefill)}"
            return f"https://wa.me/{num}"

    link_candidates = [
        s.get("whatsapp_link"),
        s.get("whatsapp_url"),
        s.get("whatsapp_href"),
    ]
    for link in link_candidates:
        if isinstance(link, str) and link.strip():
            return link.strip()
    return None

def build_whatsapp_url(phone: Optional[str], prefill: Optional[str] = None) -> Optional[str]:
    num = clean_phone_for_wa(phone)
    if not num:
        return None
    if prefill:
        return f"https://wa.me/{num}?text={quote_plus(prefill)}"
    return f"https://wa.me/{num}"

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
def is_email(s: str) -> bool:
    return bool(EMAIL_RE.match((s or "").strip().lower()))

def is_phone(s: str) -> bool:
    digits = "".join(ch for ch in (s or "") if ch.isdigit())
    return 8 <= len(digits) <= 15

def norm_phone(s: str) -> str:
    return "".join(ch for ch in (s or "") if ch.isdigit())

def wants_quote(text: str) -> bool:
    t = (text or "").lower()
    keys = ["cotiza", "cotización", "cotizar", "presupuesto", "precio", "quote"]
    return any(k in t for k in keys)

def wants_booking(text: str) -> bool:
    t = (text or "").lower()
    keys = ["agendar", "agenda", "cita", "reunión", "reunion", "demo", "llamada", "calendar"]
    return any(k in t for k in keys)

def _parse_date_input(raw: str) -> Optional[str]:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            datetime.strptime(s, "%Y-%m-%d")
            return s
        if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", s):
            dt = datetime.strptime(s, "%d/%m/%Y")
            return dt.strftime("%Y-%m-%d")
    except Exception:
        return None
    return None

def _parse_time_input(raw: str) -> Optional[str]:
    s = (raw or "").strip()
    if not re.fullmatch(r"\d{1,2}:\d{2}", s):
        return None
    try:
        dt = datetime.strptime(s, "%H:%M")
        return dt.strftime("%H:%M")
    except Exception:
        return None

def normalize_booking_fields(raw_fields: Any) -> List[str]:
    fields = raw_fields if isinstance(raw_fields, list) else BOOKING_DEFAULT_FIELDS
    normalized: List[str] = []
    for f in fields:
        key = str(f or "").strip().lower()
        if key in BOOKING_FIELD_DEFS and key not in normalized:
            normalized.append(key)
    if "date" not in normalized:
        normalized.append("date")
    if "time" not in normalized:
        normalized.append("time")
    if not normalized:
        return BOOKING_DEFAULT_FIELDS.copy()
    return normalized

def calendar_cfg_from_tenant(t: Optional[dict]) -> dict:
    settings = (t or {}).get("settings", {}) or {}
    fields = normalize_booking_fields(settings.get("booking_collect_fields"))
    duration = settings.get("booking_duration_minutes", 30)
    try:
        duration = int(duration)
    except Exception:
        duration = 30
    duration = max(15, min(180, duration))
    return {
        "enabled": bool(settings.get("google_calendar_enabled")),
        "calendar_id": (settings.get("google_calendar_id") or GOOGLE_CALENDAR_DEFAULT_ID or "").strip(),
        "timezone": (settings.get("booking_timezone") or GOOGLE_CALENDAR_DEFAULT_TZ or "America/Mexico_City").strip(),
        "duration_minutes": duration,
        "collect_fields": fields,
    }

def google_oauth_configured() -> bool:
    return bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET and GOOGLE_REDIRECT_URI)

def google_calendar_has_user_connection(t: Optional[dict]) -> bool:
    settings = (t or {}).get("settings", {}) or {}
    return bool(settings.get("google_refresh_token"))

def google_calendar_ready_for_tenant(t: Optional[dict]) -> bool:
    cfg = calendar_cfg_from_tenant(t)
    return bool(
        cfg["enabled"]
        and cfg["calendar_id"]
        and (google_calendar_has_user_connection(t) or _load_google_service_account_info())
    )

def google_calendar_auth_mode_for_tenant(t: Optional[dict]) -> str:
    if google_calendar_has_user_connection(t):
        return "oauth"
    if _load_google_service_account_info():
        return "service_account"
    return "none"

def _load_google_service_account_info() -> Optional[dict]:
    raw_json = (os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "") or "").strip()
    file_path = (os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "") or "").strip()
    info: Optional[dict] = None
    if raw_json:
        candidate = raw_json
        if not raw_json.startswith("{"):
            try:
                candidate = base64.b64decode(raw_json).decode("utf-8")
            except Exception:
                candidate = raw_json
        try:
            info = json.loads(candidate)
        except Exception:
            log.warning("GOOGLE_SERVICE_ACCOUNT_JSON no es JSON válido")
    elif file_path:
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                info = json.load(f)
        except Exception as e:
            log.warning(f"GOOGLE_SERVICE_ACCOUNT_FILE inválido: {e}")
    if not info:
        return None
    if isinstance(info.get("private_key"), str):
        info["private_key"] = info["private_key"].replace("\\n", "\n")
    if not info.get("client_email") or not info.get("private_key"):
        return None
    if not info.get("token_uri"):
        info["token_uri"] = "https://oauth2.googleapis.com/token"
    return info

def _parse_google_token_expiry(raw: Any) -> Optional[datetime]:
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, (int, float)):
        return datetime.fromtimestamp(float(raw), tz=timezone.utc)
    if isinstance(raw, str):
        candidate = raw.strip()
        if not candidate:
            return None
        try:
            if candidate.endswith("Z"):
                candidate = candidate[:-1] + "+00:00"
            parsed = datetime.fromisoformat(candidate)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except Exception:
            return None
    return None

def _google_token_expiry_iso(expires_in: int) -> str:
    exp = datetime.now(timezone.utc) + timedelta(seconds=max(60, expires_in))
    return exp.isoformat()

async def get_google_service_account_access_token() -> str:
    now = int(time.time())
    token = GOOGLE_ACCESS_TOKEN_CACHE.get("token") or ""
    exp = int(GOOGLE_ACCESS_TOKEN_CACHE.get("exp") or 0)
    if token and exp - GOOGLE_TOKEN_REFRESH_BUFFER_SECONDS > now:
        return token

    sa = _load_google_service_account_info()
    if not sa:
        raise RuntimeError("Google Service Account no configurado")

    iat = now
    exp_new = now + 3600
    assertion = jwt.encode(
        {
            "iss": sa["client_email"],
            "scope": "https://www.googleapis.com/auth/calendar.events",
            "aud": sa.get("token_uri", "https://oauth2.googleapis.com/token"),
            "iat": iat,
            "exp": exp_new,
        },
        sa["private_key"],
        algorithm="RS256",
    )

    async with httpx.AsyncClient(timeout=20) as hc:
        resp = await hc.post(
            sa.get("token_uri", "https://oauth2.googleapis.com/token"),
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"No se pudo obtener token de Google ({resp.status_code})")
    payload = resp.json()
    access_token = payload.get("access_token") or ""
    expires_in = int(payload.get("expires_in") or 3600)
    if not access_token:
        raise RuntimeError("Token de Google vacío")
    GOOGLE_ACCESS_TOKEN_CACHE["token"] = access_token
    GOOGLE_ACCESS_TOKEN_CACHE["exp"] = now + expires_in
    return access_token

async def refresh_google_user_access_token(t: Optional[dict]) -> str:
    settings = (t or {}).get("settings", {}) or {}
    refresh_token = (settings.get("google_refresh_token") or "").strip()
    tenant_slug = (t or {}).get("slug") or ""

    if not refresh_token:
        raise RuntimeError("La cuenta de Google no está conectada para este tenant")
    if not google_oauth_configured():
        raise RuntimeError("Google OAuth no está configurado en el backend")

    async with httpx.AsyncClient(timeout=20) as hc:
        resp = await hc.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

    if resp.status_code >= 400:
        log.error(f"Google refresh token failed for tenant {tenant_slug}: {resp.text}")
        raise RuntimeError("No se pudo refrescar la sesión de Google")

    payload = resp.json()
    access_token = (payload.get("access_token") or "").strip()
    expires_in = int(payload.get("expires_in") or 3600)
    if not access_token:
        raise RuntimeError("Google no devolvió access_token")

    patch = {
        "google_access_token": access_token,
        "google_token_expiry": _google_token_expiry_iso(expires_in),
    }
    await merge_tenant_settings(tenant_slug, patch)
    return access_token

async def get_google_access_token_for_tenant(t: Optional[dict]) -> str:
    settings = (t or {}).get("settings", {}) or {}
    access_token = (settings.get("google_access_token") or "").strip()
    expiry = _parse_google_token_expiry(settings.get("google_token_expiry"))
    now = datetime.now(timezone.utc)

    if google_calendar_has_user_connection(t):
        if access_token and expiry and expiry - timedelta(seconds=GOOGLE_TOKEN_REFRESH_BUFFER_SECONDS) > now:
            return access_token
        return await refresh_google_user_access_token(t)

    return await get_google_service_account_access_token()

async def fetch_google_user_email(access_token: str) -> str:
    async with httpx.AsyncClient(timeout=20) as hc:
        resp = await hc.get(
            "https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if resp.status_code >= 400:
        raise RuntimeError("No se pudo obtener el email de la cuenta de Google")
    return (resp.json().get("email") or "").strip()

async def list_google_calendars_for_tenant(t: Optional[dict]) -> List[dict]:
    if not google_calendar_has_user_connection(t):
        return []

    access_token = await get_google_access_token_for_tenant(t)
    async with httpx.AsyncClient(timeout=20) as hc:
        resp = await hc.get(
            "https://www.googleapis.com/calendar/v3/users/me/calendarList",
            headers={"Authorization": f"Bearer {access_token}"},
            params={"minAccessRole": "writer", "showHidden": "false"},
        )
    if resp.status_code >= 400:
        log.error(f"Google calendar list failed for tenant {(t or {}).get('slug')}: {resp.text}")
        raise RuntimeError("No se pudo cargar la lista de calendarios de Google")

    items = resp.json().get("items", []) or []
    calendars: List[dict] = []
    for item in items:
        calendars.append({
            "id": item.get("id"),
            "summary": item.get("summary") or item.get("id") or "Sin nombre",
            "primary": bool(item.get("primary")),
            "access_role": item.get("accessRole") or "",
            "time_zone": item.get("timeZone") or "",
        })
    calendars.sort(key=lambda c: (not c["primary"], c["summary"].lower()))
    return calendars

async def create_google_calendar_event(t: Optional[dict], sid: str, booking_data: dict, *, tentative: bool = False) -> dict:
    cfg = calendar_cfg_from_tenant(t)
    if not cfg["calendar_id"]:
        raise RuntimeError("Calendar ID no configurado")

    date_s = booking_data.get("date")
    time_s = booking_data.get("time")
    if not date_s or not time_s:
        raise RuntimeError("Faltan fecha/hora para crear la cita")

    try:
        tz = ZoneInfo(cfg["timezone"])
    except Exception:
        tz = ZoneInfo("UTC")

    dt_start = datetime.strptime(f"{date_s} {time_s}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    try:
        duration_minutes = max(15, min(180, int(booking_data.get("duration_minutes") or cfg["duration_minutes"])))
    except (TypeError, ValueError):
        duration_minutes = cfg["duration_minutes"]
    dt_end = dt_start + timedelta(minutes=duration_minutes)

    summary = f"{'Reserva pendiente de pago' if tentative else 'Cita'} - {booking_data.get('name') or 'Nuevo prospecto'}"
    appointment_type = booking_data.get("appointment_type") or booking_data.get("service")
    if appointment_type:
        summary = f"{summary} ({appointment_type})"

    lines = [
        f"Session ID: {sid}",
        f"Tenant: {(t or {}).get('slug', 'public')}",
        "",
        "Datos recolectados:",
    ]
    for key in booking_data.get("collected_fields") or cfg["collect_fields"]:
        val = booking_data.get(key)
        if not val:
            continue
        label = BOOKING_FIELD_DEFS.get(key, {}).get("label", key)
        lines.append(f"- {label}: {val}")
    description = "\n".join(lines)

    event_payload: Dict[str, Any] = {
        "summary": summary,
        "description": description,
        "status": "tentative" if tentative else "confirmed",
        "start": {"dateTime": dt_start.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": cfg["timezone"]},
        "end": {"dateTime": dt_end.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": cfg["timezone"]},
    }
    if tentative:
        event_payload["extendedProperties"] = {"private": {
            "acidia_appointment_hold": "true",
            "acidia_hold_expires_at": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
            "acidia_contact_email": booking_data.get("email") if is_email(str(booking_data.get("email") or "")) else "",
        }}
    if not tentative and booking_data.get("email") and is_email(booking_data["email"]):
        event_payload["attendees"] = [{"email": booking_data["email"]}]

    token = await get_google_access_token_for_tenant(t)
    calendar_id = quote(cfg["calendar_id"], safe="")
    url = f"https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events"

    async with httpx.AsyncClient(timeout=20) as hc:
        resp = await hc.post(
            url,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json=event_payload,
        )
    if resp.status_code >= 400:
        log.error(f"Google Calendar create event error {resp.status_code}: {resp.text}")
        raise RuntimeError(f"Google Calendar respondió {resp.status_code}")
    out = resp.json()
    return {
        "id": out.get("id"),
        "html_link": out.get("htmlLink"),
        "hangout_link": out.get("hangoutLink"),
        "status": out.get("status"),
        "start": out.get("start"),
        "end": out.get("end"),
    }


async def update_google_calendar_event(t: Optional[dict], event_id: str, *, delete: bool = False) -> bool:
    cfg = calendar_cfg_from_tenant(t)
    if not cfg["calendar_id"] or not event_id:
        return False
    token = await get_google_access_token_for_tenant(t)
    calendar_id = quote(cfg["calendar_id"], safe="")
    url = f"https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events/{quote(event_id, safe='')}"
    async with httpx.AsyncClient(timeout=20) as hc:
        if delete:
            response = await hc.delete(url, headers={"Authorization": f"Bearer {token}"})
        else:
            current = await hc.get(url, headers={"Authorization": f"Bearer {token}"})
            if current.status_code != 200:
                return False
            event = current.json()
            private = ((event.get("extendedProperties") or {}).get("private") or {})
            if event.get("status") == "confirmed" or private.get("acidia_appointment_hold") == "false":
                return True
            expires = private.get("acidia_hold_expires_at")
            if expires:
                try:
                    if datetime.fromisoformat(expires.replace("Z", "+00:00")) <= datetime.now(timezone.utc):
                        await hc.delete(url, headers={"Authorization": f"Bearer {token}"})
                        return False
                except (TypeError, ValueError):
                    return False
            summary = str(event.get("summary") or "Cita")
            summary = summary.replace("Reserva pendiente de pago - ", "Cita confirmada - ", 1)
            attendees = event.get("attendees", [])
            hold_email = str(private.get("acidia_contact_email") or "")
            if hold_email and is_email(hold_email) and not any(item.get("email") == hold_email for item in attendees):
                attendees.append({"email": hold_email})
            response = await hc.patch(
                url,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                params={"sendUpdates": "all"},
                json={
                    "status": "confirmed",
                    "summary": summary,
                    "attendees": attendees,
                    "extendedProperties": {"private": {**private, "acidia_appointment_hold": "false"}},
                },
            )
    if delete and response.status_code == 404:
        return True
    return response.status_code in ({200, 204} if delete else {200})


async def cleanup_expired_google_appointment_holds(t: Optional[dict]) -> None:
    cfg = calendar_cfg_from_tenant(t)
    if not cfg["calendar_id"]:
        return
    try:
        token = await get_google_access_token_for_tenant(t)
        calendar_id = quote(cfg["calendar_id"], safe="")
        async with httpx.AsyncClient(timeout=20) as hc:
            response = await hc.get(
                f"https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events",
                headers={"Authorization": f"Bearer {token}"},
                params={"privateExtendedProperty": "acidia_appointment_hold=true", "singleEvents": "true", "maxResults": 250},
            )
        if response.status_code != 200:
            return
        now = datetime.now(timezone.utc)
        for event in response.json().get("items", []):
            private = ((event.get("extendedProperties") or {}).get("private") or {})
            expires = private.get("acidia_hold_expires_at")
            if not expires:
                continue
            try:
                expiration = datetime.fromisoformat(expires.replace("Z", "+00:00"))
            except (TypeError, ValueError):
                continue
            if expiration <= now and event.get("id"):
                await update_google_calendar_event(t, event["id"], delete=True)
    except Exception as error:
        log.warning("Could not clean expired Google appointment holds: %s", error)

def booking_question_for_field(field_key: str) -> str:
    return BOOKING_FIELD_DEFS.get(field_key, {}).get("question") or "Compárteme este dato, por favor."

def validate_booking_field_value(field_key: str, raw_value: str) -> tuple[bool, str, str]:
    value = (raw_value or "").strip()
    if not value:
        return False, "", "Este campo es requerido."
    if field_key == "email":
        if not is_email(value):
            return False, "", "Ese correo no parece válido. Intenta de nuevo."
        return True, value.lower(), ""
    if field_key in {"whatsapp", "phone"}:
        if not is_phone(value):
            return False, "", "Ese número no parece válido. Incluye lada, por favor."
        return True, norm_phone(value), ""
    if field_key == "date":
        norm = _parse_date_input(value)
        if not norm:
            return False, "", "Fecha inválida. Usa YYYY-MM-DD o DD/MM/YYYY."
        return True, norm, ""
    if field_key == "time":
        norm = _parse_time_input(value)
        if not norm:
            return False, "", "Hora inválida. Usa formato 24h HH:MM."
        return True, norm, ""
    return True, value, ""

def valid_slug(slug: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9\-]{1,40}", (slug or "")))

_SENSITIVE_KEY_PARTS = ("token", "secret", "password", "api_key", "private_key", "credential")

def sanitize_public_data(value: Any) -> Any:
    """Remove credentials recursively before returning tenant data to a browser."""
    if isinstance(value, dict):
        return {
            key: sanitize_public_data(item)
            for key, item in value.items()
            if not any(part in str(key).lower() for part in _SENSITIVE_KEY_PARTS)
        }
    if isinstance(value, list):
        return [sanitize_public_data(item) for item in value]
    return value

def reject_secret_settings_patch(settings: Dict[str, Any]) -> None:
    """Prevent general settings endpoints from creating or overwriting credentials."""
    if not isinstance(settings, dict):
        raise HTTPException(400, "La configuración debe ser un objeto")
    forbidden = [
        str(key) for key in settings
        if any(part in str(key).lower() for part in _SENSITIVE_KEY_PARTS)
    ]
    if forbidden:
        raise HTTPException(
            400,
            "Las credenciales se gestionan desde sus integraciones; no se aceptan en ajustes generales."
        )

def is_acidia_admin(current: dict) -> bool:
    """Only explicitly allowlisted accounts can perform platform-level actions."""
    email = (current.get("email") or "").strip().lower()
    return bool(email and email in ACIDIA_ADMIN_EMAILS)

#---- Modelos de Checkout 

class CheckoutItemIn(BaseModel):
    price_id: Optional[str] = None
    product_id: Optional[str] = None
    quantity: int = 1
    mode: Optional[str] = None  # "payment" | "subscription" | None (auto)

class CheckoutLineItemIn(BaseModel):
    price: str
    quantity: int = 1

#Modelo de chekout para whatsapp

class SendWaCheckoutIn(BaseModel):
    to: str                         # E.164 o con lada; ej. 52155...
    price_id: Optional[str] = None
    product_id: Optional[str] = None
    plan: Optional[str] = None      # "starter" | "meta"
    quantity: int = 1
    mode: Optional[str] = None     


# ── DB helpers ─────────────────────────────────────────────────────────
def to_sqlalchemy_url(url: str, driver: str = "asyncpg") -> str:
    """Normaliza una URL de Postgres al esquema correcto para SQLAlchemy.

    driver: 'asyncpg' (por defecto) o 'psycopg'.
    """
    if not url:
        return ""
    # Normaliza prefijo básico
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    # Elimina sufijos de driver previos si existen
    url = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    url = url.replace("postgresql+psycopg://", "postgresql://", 1)

    p = urlparse(url)
    q = dict(parse_qsl(p.query, keep_blank_values=True))
    # Normaliza parámetros SSL comunes
    if "sslmode" in q:
        val = (q.pop("sslmode") or "").lower()
        if val in ("disable", "allow", "prefer", "require", "verify-ca", "verify-full"):
            q["ssl"] = val
    if "ssl" in q:
        v = (q["ssl"] or "").lower()
        if v in ("true", "1", "yes"):
            q["ssl"] = "require"
        elif v in ("false", "0", "no"):
            q["ssl"] = "disable"
    if "ssl" not in q:
        q["ssl"] = "require"
    new_query = urlencode(q)
    # Selecciona esquema según driver deseado
    scheme = "postgresql+psycopg" if driver == "psycopg" else "postgresql+asyncpg"
    return urlunparse((scheme, p.netloc, p.path, p.params, new_query, p.fragment))

async def merge_tenant_settings(slug: str, patch: dict):
    if not db_engine:
        raise HTTPException(503, "Database not configured")
    async with db_engine.begin() as conn:
        await conn.execute(
            text("""
                UPDATE tenants
                SET settings = COALESCE(settings,'{}'::jsonb) || CAST(:patch AS JSONB),
                    updated_at = NOW()
                WHERE slug = :slug
            """),
            {"slug": slug, "patch": json.dumps(patch)}
        )

async def find_tenant_by_acct(acct_id: str) -> Optional[str]:
    if not (db_engine and acct_id):
        return None
    async with db_engine.connect() as conn:
        row = (await conn.execute(
            text("SELECT slug FROM tenants WHERE settings->>'stripe_acct' = :acct LIMIT 1"),
            {"acct": acct_id}
        )).first()
    return row[0] if row else None

def _tenant_stripe_acct(t: Optional[dict]) -> str:
    tenant = t or {}
    settings = tenant.get("settings") or {}
    return str(tenant.get("stripe_acct") or settings.get("stripe_acct") or "")

def _tenant_stripe_prices(t: Optional[dict]) -> dict:
    return ((t or {}).get("settings") or {}).get("stripe_prices") or {}

# Precios por plan en centavos MXN (para la cuenta de la plataforma)
_PLATFORM_PLAN_CENTS: dict = {
    "starter":           50_000,  # Legacy plan
    "starter_web":       250_000, # $2,500 MXN/mes
    "ecommerce":         400_000, # $4,000 MXN/mes
    "addon-whatsapp":    50_000,  # $500 MXN/mes
    "addon-ecommerce":   50_000,  # $500 MXN/mes
    "meta":             100_000,  # $1,000 MXN/mes (alias legacy)
}

_PLATFORM_PLAN_NAMES: dict = {
    "starter":         "Acid IA – Plan Starter (legacy)",
    "starter_web":     "AcidIA – Starter Web",
    "ecommerce":       "AcidIA – E-commerce",
    "addon-whatsapp":  "Acid IA – Add-on WhatsApp",
    "addon-ecommerce": "Acid IA – Add-on E-commerce",
    "meta":            "Acid IA – Plan Meta",
}


async def ensure_platform_prices(t: dict) -> dict:
    """Crea/recupera precios en la cuenta de la plataforma (sin Stripe Connect).
    Si el monto esperado cambió, crea un nuevo precio (Stripe no permite editar amounts)."""
    prices = _tenant_stripe_prices(t).copy()
    changed = False

    for plan_key, cents in _PLATFORM_PLAN_CENTS.items():
        existing_id = prices.get(plan_key)
        needs_new = not existing_id

        if existing_id and not needs_new:
            try:
                existing_price = stripe.Price.retrieve(existing_id)
                if existing_price.unit_amount != cents:
                    needs_new = True
            except Exception:
                needs_new = True

        if needs_new:
            p = stripe.Price.create(
                currency="mxn",
                unit_amount=cents,
                recurring={"interval": "month"},
                product_data={"name": _PLATFORM_PLAN_NAMES[plan_key]},
            )
            prices[plan_key] = p.id
            changed = True

    if changed:
        await merge_tenant_settings(t["slug"], {"stripe_prices": prices})

    return prices


async def ensure_prices_for_tenant(t: dict, mxn_starter_cents: int = 150000, mxn_meta_cents: int = 100000) -> dict:
    acct = _tenant_stripe_acct(t)
    if not acct:
        raise HTTPException(400, "Tenant sin stripe_acct (conecta Stripe primero)")

    prices = _tenant_stripe_prices(t).copy()
    changed = False

    if "starter" not in prices:
        p = stripe.Price.create(
            currency="mxn",
            unit_amount=mxn_starter_cents,
            recurring={"interval": "month"},
            product_data={"name": "ZIA Starter"},
            stripe_account=acct,
        )
        prices["starter"] = p.id
        changed = True

    if "meta" not in prices:
        p = stripe.Price.create(
            currency="mxn",
            unit_amount=mxn_meta_cents,
            recurring={"interval": "month"},
            product_data={"name": "ZIA Meta"},
            stripe_account=acct,
        )
        prices["meta"] = p.id
        changed = True

    if changed:
        await merge_tenant_settings(t["slug"], {"stripe_prices": prices})

    return prices


async def _create_checkout_for_any(
    t: Optional[dict],
    price_id: Optional[str] = None,
    product_id: Optional[str] = None,
    qty: int = 1,
    mode: Optional[str] = None
) -> dict:
    acct = _tenant_stripe_acct(t)
    if not acct:
        raise HTTPException(400, "Tenant no tiene Stripe conectado (stripe_acct)")

    if not price_id and product_id:
        try:
            prod = stripe.Product.retrieve(product_id, expand=["default_price"], stripe_account=acct)
            dp = getattr(prod, "default_price", None)
            price_id = getattr(dp, "id", "") if dp else ""
        except Exception as e:
            log.error(f"Stripe Product.retrieve error: {e}")
            raise HTTPException(400, "Producto sin price válido")

    if not price_id:
        raise HTTPException(400, "Falta price_id o product_id con default_price")

    if mode is None:
        try:
            price = stripe.Price.retrieve(price_id, stripe_account=acct)
            mode = "subscription" if getattr(price, "recurring", None) else "payment"
        except Exception as e:
            log.warning(f"No se pudo leer Price para autodetección, fallback a 'payment': {e}")
            mode = "payment"

    if mode not in {"payment", "subscription"}:
        raise HTTPException(400, "mode inválido (usa 'payment' o 'subscription')")

    try:
        kwargs = dict(
            mode=mode,
            line_items=[{"price": price_id, "quantity": max(1, int(qty))}],
            success_url=f"{SITE_URL}/pago-exitoso?sid={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{SITE_URL}/pago-cancelado",
            metadata={
                "tenant": (t or {}).get("slug", "public"),
                "source": "catalog",
                "price_id": price_id,
                "product_id": product_id or None,
            },
            stripe_account=acct,
        )
        if mode == "payment":
            kwargs["customer_creation"] = "always"

        session = stripe.checkout.Session.create(**kwargs)

    except Exception as e:
        log.error(f"Stripe checkout.Session.create error: {e}")
        raise HTTPException(502, "No se pudo crear la sesión de pago")

    return {"id": session.id, "url": session.url, "mode": mode}



ASYNC_DB_URL = to_sqlalchemy_url(DATABASE_URL, DB_DRIVER)
db_engine: Optional[AsyncEngine] = None

@app.on_event("startup")
async def on_startup():
    global db_engine

    # Validar secretos críticos
    required_secrets = {
        "AUTH_SECRET": AUTH_SECRET,
        "ADMIN_KEY": ADMIN_KEY,
    }
    missing = [k for k, v in required_secrets.items() if not v or not v.strip()]
    if missing:
        raise RuntimeError(f"❌ Secretos requeridos no configurados: {', '.join(missing)}")

    # Validar secretos de servicios si están en uso
    if STRIPE_SECRET_KEY and not STRIPE_WEBHOOK_SECRET:
        log.warning("⚠️  STRIPE_SECRET_KEY configurado pero falta STRIPE_WEBHOOK_SECRET")

    if (TWILIO_ACCOUNT_SID or TWILIO_AUTH_TOKEN) and not (TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN):
        log.warning("⚠️  Credenciales de Twilio incompletas")

    log.info("✅ Validación de secretos completada")

    # DB: si no hay URL, seguimos sin persistencia
    if not ASYNC_DB_URL:
        log.warning("DATABASE_URL no seteado: corriendo sin persistencia")
        db_engine = None
    else:
        db_engine = create_async_engine(
            ASYNC_DB_URL,
            echo=False,
            pool_pre_ping=True,
        )

        try:
            async with db_engine.begin() as conn:
                # Evita que Render se “cuelgue” si la DB tarda
                await asyncio.wait_for(conn.execute(text("SELECT 1")), timeout=5.0)

                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS tenants (
                        id SERIAL PRIMARY KEY,
                        slug TEXT UNIQUE NOT NULL,
                        name TEXT NOT NULL,
                        whatsapp TEXT,
                        settings JSONB DEFAULT '{}'::jsonb,
                        created_at TIMESTAMPTZ DEFAULT NOW(),
                        updated_at TIMESTAMPTZ DEFAULT NOW()
                    );
                """))
                await conn.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_tenants_slug ON tenants(slug)"
                ))
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS leads (
                        id SERIAL PRIMARY KEY,
                        tenant_slug TEXT NOT NULL,
                        session_id TEXT NOT NULL,
                        name TEXT,
                        method TEXT CHECK (method IN ('whatsapp','email','llamada')),
                        contact TEXT,
                        meta JSONB DEFAULT '{}'::jsonb,
                        created_at TIMESTAMPTZ DEFAULT NOW()
                    );
                """))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_leads_tenant ON leads(tenant_slug)"
                ))
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS events (
                        id SERIAL PRIMARY KEY,
                        tenant_slug TEXT NOT NULL,
                        session_id TEXT NOT NULL,
                        type TEXT NOT NULL,
                        payload JSONB DEFAULT '{}'::jsonb,
                        created_at TIMESTAMPTZ DEFAULT NOW()
                    );
                """))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_events_tenant ON events(tenant_slug, type, created_at DESC)"
                ))
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS users (
                        id SERIAL PRIMARY KEY,
                        tenant_slug TEXT NOT NULL,
                        email TEXT UNIQUE NOT NULL,
                        password_hash TEXT NOT NULL,
                        role TEXT DEFAULT 'tenant_admin',
                        created_at TIMESTAMPTZ DEFAULT NOW(),
                        updated_at TIMESTAMPTZ DEFAULT NOW()
                    );
                """))
                await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS must_change_password BOOLEAN NOT NULL DEFAULT FALSE"))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_users_tenant ON users(tenant_slug)"
                ))
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS tenant_usage_monthly (
                        tenant_slug TEXT NOT NULL,
                        period_start TIMESTAMPTZ NOT NULL,
                        input_tokens BIGINT NOT NULL DEFAULT 0,
                        output_tokens BIGINT NOT NULL DEFAULT 0,
                        reserved_input_tokens BIGINT NOT NULL DEFAULT 0,
                        reserved_output_tokens BIGINT NOT NULL DEFAULT 0,
                        whatsapp_utility_messages INTEGER NOT NULL DEFAULT 0,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        PRIMARY KEY (tenant_slug, period_start)
                    )
                """))
                await conn.execute(text("ALTER TABLE tenant_usage_monthly ADD COLUMN IF NOT EXISTS reserved_input_tokens BIGINT NOT NULL DEFAULT 0"))
                await conn.execute(text("ALTER TABLE tenant_usage_monthly ADD COLUMN IF NOT EXISTS reserved_output_tokens BIGINT NOT NULL DEFAULT 0"))
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS mercadolibre_pending_answers (
                        id BIGSERIAL PRIMARY KEY,
                        tenant_slug TEXT NOT NULL,
                        question_id BIGINT NOT NULL,
                        question_text TEXT NOT NULL,
                        draft_text TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'pending',
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        approved_at TIMESTAMPTZ,
                        UNIQUE (tenant_slug, question_id)
                    )
                """))
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS password_reset_tokens (
                        id BIGSERIAL PRIMARY KEY,
                        user_id INTEGER NOT NULL,
                        email TEXT NOT NULL,
                        token_hash TEXT NOT NULL,
                        expires_at TIMESTAMPTZ NOT NULL,
                        used_at TIMESTAMPTZ NULL,
                        requested_ip TEXT,
                        created_at TIMESTAMPTZ DEFAULT NOW()
                    );
                """))
                await conn.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_password_reset_token_hash ON password_reset_tokens(token_hash)"
                ))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_password_reset_user_id ON password_reset_tokens(user_id)"
                ))
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS messages (
                        id BIGSERIAL PRIMARY KEY,
                        tenant_slug TEXT NOT NULL,
                        session_id TEXT,
                        channel TEXT,
                        direction TEXT CHECK (direction IN ('in','out')),
                        author TEXT,
                        content TEXT,
                        payload JSONB DEFAULT '{}'::jsonb,
                        created_at TIMESTAMPTZ DEFAULT NOW()
                    );
                """))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_messages_tenant ON messages(tenant_slug, created_at DESC)"
                ))

            log.info("Postgres listo ✅")

        except Exception as e:
            # No bloquees el arranque si la DB falla/tarda
            log.error(f"DB startup check failed, continuo sin persistencia: {e}")
            db_engine = None

    # Twilio: inicializa si hay credenciales
    app.state.twilio = None
    if TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN:
        try:
            app.state.twilio = TwilioClient(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
            log.info("Twilio listo ✅")
        except Exception as e:
            log.warning(f"Twilio no inicializado: {e}")

    # Iniciar tarea de limpieza de sesiones en background
    asyncio.create_task(cleanup_old_sessions())
    log.info("🧹 Tarea de limpieza de sesiones iniciada")


async def store_event(tenant_slug: str, sid: str, etype: str, payload: dict | None = None):
    if not db_engine:
        return
    async with db_engine.begin() as conn:
        await conn.execute(
            text("""INSERT INTO events (tenant_slug, session_id, type, payload)
                    VALUES (:tenant, :sid, :type, CAST(:payload AS JSONB))"""),
            {"tenant": tenant_slug or "public", "sid": sid, "type": etype, "payload": json.dumps(payload or {})}
        )


async def log_message(tenant_slug: str, sid: str, channel: str, direction: str, content: str, author: Optional[str] = None, payload: Optional[dict] = None, page_id: Optional[str] = None):
    if not db_engine:
        return
    async with db_engine.begin() as conn:
        await conn.execute(
            text("""INSERT INTO messages (tenant_slug, session_id, channel, direction, author, content, payload, page_id)
                    VALUES (:tenant, :sid, :channel, :direction, :author, :content, CAST(:payload AS JSONB), :page_id)"""),
            {
                "tenant": tenant_slug or "public",
                "sid": sid,
                "channel": channel,
                "direction": direction,
                "author": author,
                "content": content[:MAX_MESSAGE_CONTENT_LENGTH] if content else None,
                "payload": json.dumps(payload or {}),
                "page_id": page_id,
            }
        )


async def fetch_meta_participant_profile(
    page_token: Optional[str],
    participant_id: Optional[str],
    platform: str = "facebook",
) -> Optional[dict]:
    if not page_token or not participant_id:
        return None

    cache_key = f"{platform}:{participant_id}"
    cached = PARTICIPANT_PROFILE_CACHE.get(cache_key)
    now = time.time()
    if cached and now - cached[0] < PARTICIPANT_PROFILE_TTL_SECONDS:
        PARTICIPANT_PROFILE_CACHE.move_to_end(cache_key)
        return cached[1]

    fields = "id,name,username,profile_pic" if platform == "instagram" else "id,name,first_name,last_name,profile_pic"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(
                f"{GRAPH}/{participant_id}",
                params={"fields": fields},
                headers={"Authorization": f"Bearer {page_token}"},
            )
        if resp.status_code != 200:
            log.debug(f"Meta participant profile unavailable platform={platform} id={participant_id}: {resp.text}")
            return None

        data = resp.json()
        full_name = (data.get("name") or " ".join(
            part for part in [data.get("first_name"), data.get("last_name")] if part
        )).strip()
        profile = {
            "id": str(data.get("id") or participant_id),
            "name": full_name or data.get("username") or str(participant_id),
            "username": data.get("username"),
            "profile_pic": data.get("profile_pic") or data.get("profile_picture_url"),
        }
        PARTICIPANT_PROFILE_CACHE[cache_key] = (now, profile)
        PARTICIPANT_PROFILE_CACHE.move_to_end(cache_key)
        while len(PARTICIPANT_PROFILE_CACHE) > PARTICIPANT_PROFILE_CACHE_MAX:
            PARTICIPANT_PROFILE_CACHE.popitem(last=False)
        return profile
    except Exception as e:
        log.debug(f"Meta participant profile fetch failed platform={platform} id={participant_id}: {e}")
        return None


def _twilio_req_is_valid(request: Request, auth_token: str) -> bool:
    """Valida la firma de Twilio en webhooks para prevenir solicitudes falsificadas."""
    if not TWILIO_VALIDATE_SIGNATURE:
        return True

    if not auth_token:
        log.warning("TWILIO_VALIDATE_SIGNATURE activado pero auth_token vacío")
        return False

    try:
        sig = request.headers.get("X-Twilio-Signature", "")
        if not sig:
            log.warning("Solicitud Twilio sin X-Twilio-Signature header")
            return False

        # Construir URL completa usando BACKEND_URL para coincidir con lo que Twilio firmó
        backend_url = os.getenv("BACKEND_URL", "").rstrip("/")
        if backend_url:
            path_with_query = str(request.url).split(request.headers.get("host", ""), 1)[-1]
            # Reconstruir con scheme+host del BACKEND_URL
            from urllib.parse import urlparse as _urlparse
            _parsed = _urlparse(str(request.url))
            url = backend_url + _parsed.path + (f"?{_parsed.query}" if _parsed.query else "")
        else:
            url = str(request.url)

        # Obtener parámetros del form body
        validator = RequestValidator(auth_token)

        # Para validación, necesitamos los parámetros del POST como dict
        # RequestValidator espera un dict de strings
        params = {}
        if request.method == "POST":
            # Los parámetros ya están en request.form pero necesitamos convertirlos
            # Twilio envía application/x-www-form-urlencoded
            body = getattr(request.state, "_twilio_body", {})
            params = {k: v for k, v in body.items()}

        is_valid = validator.validate(url, params, sig)
        if not is_valid:
            log.warning(f"Firma Twilio inválida para URL: {url}")

        return is_valid
    except Exception as e:
        log.error(f"Error validando firma Twilio: {e}")
        return False

async def twilio_send_whatsapp(tenant_slug: str, to_e164: str, text: str, category: Optional[str] = None) -> dict:
    is_utility = str(category or "").strip().lower() == "utility"
    if is_utility:
        await reserve_utility_message(tenant_slug)
    try:
        t = await fetch_tenant(tenant_slug)
        provider = str(((t or {}).get("settings") or {}).get("whatsapp_provider") or "").strip().lower()
        if provider == "meta_cloud":
            return await meta_whatsapp_send_text(t, to_e164, text)
        client_t = get_twilio_client_for_tenant(t) or getattr(app.state, "twilio", None)
        if not client_t:
            raise RuntimeError("Twilio no configurado para el tenant")
        _, _, wa_from, _ = twilio_cfg_from_tenant(t)
        msg = await asyncio.to_thread(
            client_t.messages.create,
            from_=wa_from,
            to=f"whatsapp:{to_e164}" if not to_e164.startswith("whatsapp:") else to_e164,
            body=text
        )
        return {"sid": msg.sid}
    except Exception:
        if is_utility:
            await release_utility_message(tenant_slug)
        raise

async def twilio_send_sms(tenant_slug: str, to_e164: str, text: str) -> dict:
    t = await fetch_tenant(tenant_slug)
    client_t = get_twilio_client_for_tenant(t) or getattr(app.state, "twilio", None)
    if not client_t:
        raise RuntimeError("Twilio no configurado para el tenant")
    _, _, _, sms_from = twilio_cfg_from_tenant(t)
    msg = await asyncio.to_thread(
        client_t.messages.create,
        from_=sms_from,
        to=to_e164,
        body=text
    )
    return {"sid": msg.sid}


#helpers for meta tokens
def _graph_params(access_token: str) -> dict:
    """
    Genera parámetros para llamadas a la Graph API de Meta.
    Incluye el access_token y opcionalmente appsecret_proof para mayor seguridad.
    """
    params = {"access_token": access_token}
    app_secret = os.getenv("META_APP_SECRET", "")
    if app_secret:
        proof = hmac.new(
            app_secret.encode("utf-8"),
            msg=access_token.encode("utf-8"),
            digestmod=hashlib.sha256
        ).hexdigest()
        params["appsecret_proof"] = proof
    return params

async def _http_get(url, params):
    async with httpx.AsyncClient(timeout=12) as cx:
        r = await cx.get(url, params=params)
        r.raise_for_status()
        return r.json()

async def refresh_page_token_for_tenant(slug: str) -> dict:
    # Lee tenant
    async with db_engine.connect() as conn:
        row = (await conn.execute(
            text("SELECT settings FROM tenants WHERE slug=:slug"),
            {"slug": slug}
        )).first()
    if not row:
        raise RuntimeError("Tenant no encontrado")

    s = dict(row._mapping)["settings"] or {}
    user_token = (s.get("fb_user_token") or "").strip()
    page_id    = (s.get("fb_page_id") or "").strip()
    if not user_token or not page_id:
        raise RuntimeError("Faltan fb_user_token o fb_page_id en settings")

    # Opción A: volver a pedir /me/accounts (recomendada)
    data = await _http_get(f"{GRAPH}/me/accounts", {"access_token": user_token})
    page_token = None
    for p in data.get("data", []):
        if str(p.get("id")) == page_id:
            page_token = p.get("access_token")
            break
    if not page_token:
        raise RuntimeError("No pude obtener page access token para esa Page")

    patch = {"fb_page_token": page_token, "fb_page_refreshed_at": int(time.time())}
    async with db_engine.begin() as conn:
        await conn.execute(
            text("""
                UPDATE tenants
                SET settings = COALESCE(settings,'{}'::jsonb) || CAST(:p AS JSONB),
                    updated_at = NOW()
                WHERE slug = :slug
            """),
            {"slug": slug, "p": json.dumps(patch)}
        )
    return {"ok": True, "page_id": page_id}

# ── Modelos ────────────────────────────────────────────────────────────
class TenantIn(BaseModel):
    slug: str
    name: str
    whatsapp: Optional[str] = None
    settings: Dict[str, Any] = Field(default_factory=dict)

class ChatIn(BaseModel):
    message: str
    sessionId: Optional[str] = None

class ChatOut(BaseModel):
    sessionId: str
    answer: str

class EventIn(BaseModel):
    type: str
    sessionId: Optional[str] = None
    payload: Dict[str, Any] = Field(default_factory=dict)

class MetaTestReplyIn(BaseModel):
    tenant: str
    platform: str  # 'facebook'|'instagram' (alias: 'page'|'fb'|'ig')
    commentId: str
    text: Optional[str] = None
    mode: Optional[str] = "both"  # 'public'|'private'|'both'


#modelos para qr
class CheckoutQrIn(BaseModel):
    price_id: Optional[str] = None
    product_id: Optional[str] = None
    plan: Optional[str] = None
    quantity: int = 1
    mode: Optional[str] = None


class LoginIn(BaseModel):
    email: str
    password: str

class ForgotPasswordIn(BaseModel):
    email: EmailStr

class ResetPasswordIn(BaseModel):
    token: str
    new_password: str = Field(min_length=8, max_length=128)

class AdminResetUsersIn(BaseModel):
    acid_email: EmailStr
    acid_password: str = Field(min_length=8, max_length=128)
    acid_tenant_slug: str = "acid-ia"
    purge_all_users: bool = True


class AuthTokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    must_change_password: bool = False


class ChangeTemporaryPasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=10, max_length=128)

class OnboardingUpdateIn(BaseModel):
    step: Optional[int] = Field(default=None, ge=0, le=3)
    business_name: Optional[str] = Field(default=None, max_length=160)
    assistant_tone: Optional[str] = Field(default=None, max_length=80)
    contact_email: Optional[str] = Field(default=None, max_length=254)
    contact_phone: Optional[str] = Field(default=None, max_length=40)
    notification_phone: Optional[str] = Field(default=None, max_length=40)
    website_type: Optional[str] = None
    website_url: Optional[str] = Field(default=None, max_length=500)
    completed: bool = False

class MercadoLibreAnswerIn(BaseModel):
    question_id: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=2000)

class MercadoLibreDraftIn(BaseModel):
    question_id: int = Field(gt=0)
    question_text: str = Field(min_length=1, max_length=2000)
    item_title: Optional[str] = Field(default=None, max_length=200)
    draft_text: Optional[str] = Field(default=None, max_length=2000)


class TenantSettingsUpdate(BaseModel):
    whatsapp: Optional[str] = None
    settings: Dict[str, Any] = Field(default_factory=dict)


class TenantSettingsOut(BaseModel):
    slug: str
    name: str
    whatsapp: Optional[str]
    settings: Dict[str, Any]


class UserCreateIn(BaseModel):
    tenant: str
    email: EmailStr
    password: Optional[str] = None
    plan_key: str = "starter_web"


class PreRegistrationIn(BaseModel):
    # Datos de contacto
    full_name: str
    phone: str
    email: EmailStr
    # Datos de negocio
    business_name: str
    business_slug: Optional[str] = None  # Auto-generado si no se proporciona
    whatsapp_number: Optional[str] = None
    website: Optional[str] = None
    # Plan seleccionado
    plan: str  # 'starter' o 'meta'
    price_id: Optional[str] = None
    line_items: Optional[List[CheckoutLineItemIn]] = None


class PreRegistrationOut(BaseModel):
    registration_id: str
    business_slug: str
    checkout_url: str


class MessageQuery(BaseModel):
    id: int
    tenant_slug: str
    session_id: Optional[str]
    channel: Optional[str]
    direction: Optional[str]
    author: Optional[str]
    content: Optional[str]
    payload: Dict[str, Any]
    created_at: datetime


class AdminSendMessageIn(BaseModel):
    session_id: str
    message: str
    page_id: Optional[str] = None

class ConversationBotToggle(BaseModel):
    session_id: str
    enabled: bool = True


class CalendarSettingsUpdate(BaseModel):
    enabled: bool = False
    calendar_id: Optional[str] = None
    timezone: str = GOOGLE_CALENDAR_DEFAULT_TZ
    duration_minutes: int = Field(default=30, ge=15, le=180)
    collect_fields: List[str] = Field(default_factory=lambda: BOOKING_DEFAULT_FIELDS.copy())


def _mask(value: Optional[str], show: int = 4) -> Optional[str]:
    if not value:
        return None
    s = str(value)
    if len(s) <= show:
        return "*" * len(s)
    return "*" * (len(s) - show) + s[-show:]

# ── Sesiones en memoria ────────────────────────────────────────────────
SESSIONS: Dict[str, dict] = {}
MESSAGES: Dict[str, list[dict]] = {}

# Constantes para cleanup de sesiones
SESSION_MAX_AGE_HOURS = 24
SESSION_CLEANUP_INTERVAL_SECONDS = 3600  # 1 hora

now_ms = lambda: int(time.time() * 1000)

async def cleanup_old_sessions():
    """Limpia sesiones antiguas de la memoria para prevenir memory leaks."""
    while True:
        try:
            await asyncio.sleep(SESSION_CLEANUP_INTERVAL_SECONDS)

            cutoff_ms = now_ms() - (SESSION_MAX_AGE_HOURS * 3600 * 1000)
            to_delete = [
                sid for sid, session in SESSIONS.items()
                if session.get("startedAt", 0) < cutoff_ms
            ]

            for sid in to_delete:
                SESSIONS.pop(sid, None)
                MESSAGES.pop(sid, None)

            if to_delete:
                log.info(f"🧹 Limpiadas {len(to_delete)} sesiones antiguas (>{SESSION_MAX_AGE_HOURS}h)")
        except Exception as e:
            log.error(f"Error en cleanup de sesiones: {e}")

def new_session_id() -> str:
    return f"sess_{uuid.uuid4().hex}"

def ensure_session(session_id: Optional[str]) -> str:
    sid = session_id or new_session_id()
    if sid not in SESSIONS:
        SESSIONS[sid] = {"startedAt": now_ms(), "status": "active"}
        MESSAGES[sid] = []
    return sid

def session_tenant_from_sid(sid: str) -> Optional[str]:
    if not sid or ":" not in sid:
        return None
    parts = sid.split(":")
    if len(parts) < 3:
        return None
    return parts[1]

def is_session_paused(sid: str) -> bool:
    return sid in PAUSED_SESSIONS

def set_session_paused(sid: str, paused: bool) -> None:
    if not sid:
        return
    if paused:
        PAUSED_SESSIONS.add(sid)
    else:
        PAUSED_SESSIONS.discard(sid)

def add_message(sid: str, role: str, content: str):
    MESSAGES[sid].append({"role": role, "content": content, "ts": now_ms()})

def get_flow(sid: str) -> dict:
    return SESSIONS.setdefault(sid, {}).setdefault(
        "contact_flow",
        {
            "stage": None,
            "name": None,
            "method": None,
            "contact": None,
            "booking_fields": [],
            "booking_answers": {},
            "booking_index": 0,
        }
    )

def reset_contact_flow(sid: str) -> None:
    SESSIONS.setdefault(sid, {})["contact_flow"] = {
        "stage": None,
        "name": None,
        "method": None,
        "contact": None,
        "booking_fields": [],
        "booking_answers": {},
        "booking_index": 0,
    }
    SESSIONS[sid].pop("last_lead_id", None)

async def save_lead(tenant_slug: str, sid: str, name: str, method: str, contact: str, meta: dict | None = None) -> dict:
    if not db_engine:
        log.warning("DB no configurada: lead no persistido")
        return {"id": None, "tenant_slug": tenant_slug, "session_id": sid, "name": name, "method": method, "contact": contact}
    async with db_engine.begin() as conn:
        row = (await conn.execute(
            text("""INSERT INTO leads (tenant_slug, session_id, name, method, contact, meta)
                    VALUES (:tenant_slug, :sid, :name, :method, :contact, CAST(:meta AS JSONB))
                    RETURNING id, tenant_slug, session_id, name, method, contact, meta, created_at"""),
            {"tenant_slug": tenant_slug, "sid": sid, "name": name, "method": method, "contact": contact, "meta": json.dumps(meta or {})}
        )).first()
    return dict(row._mapping)

# ── Tenant + prompts ───────────────────────────────────────────────────
async def fetch_tenant(slug: str) -> Optional[dict]:
    if not db_engine or not slug:
        return None
    async with db_engine.connect() as conn:
        row = (await conn.execute(
            text("SELECT slug, name, whatsapp, settings, stripe_acct FROM tenants WHERE slug=:slug"),
            {"slug": slug}
        )).first()
    return dict(row._mapping) if row else None

async def resolve_tenant_by_whatsapp_phone_id(phone_number_id: str) -> str:
    """Resolve a Cloud API webhook to the tenant that owns its phone number."""
    if not db_engine or not phone_number_id:
        return ""
    async with db_engine.connect() as conn:
        row = (await conn.execute(
            text("SELECT slug FROM tenants WHERE COALESCE(settings->>'meta_whatsapp_phone_number_id', settings->>'whatsapp_cloud_phone_number_id') = :phone_number_id LIMIT 1"),
            {"phone_number_id": phone_number_id}
        )).first()
    return str(row.slug) if row else ""

async def resolve_tenant_by_page_or_ig_id(page_or_ig_id: str) -> str:
    """Resuelve el tenant_slug desde una page_id o ig_user_id.

    Primero busca en facebook_pages (modelo multi-tenant).
    Si no encuentra, hace fallback a tenants.settings (modelo antiguo).
    """
    if not db_engine or not page_or_ig_id:
        return ""

    async with db_engine.connect() as conn:
        # Primero: buscar en facebook_pages (modelo nuevo multi-tenant)
        row = (await conn.execute(
            text("""
                SELECT tenant_slug
                FROM facebook_pages
                WHERE page_id = :x OR ig_user_id = :x
                LIMIT 1
            """),
            {"x": str(page_or_ig_id)}
        )).first()

        if row:
            return row[0]

        # Fallback: buscar en tenants.settings (modelo antiguo)
        row = (await conn.execute(
            text("""
              SELECT slug
              FROM tenants
              WHERE settings->>'fb_page_id' = :x
                 OR settings->>'ig_user_id' = :x
                 OR EXISTS (
                      SELECT 1
                      FROM jsonb_array_elements_text(COALESCE(settings->'ig_user_ids', '[]'::jsonb)) AS elem(val)
                      WHERE elem.val = :x
                 )
              LIMIT 1
            """),
            {"x": str(page_or_ig_id)}
        )).first()

    return row[0] if row else ""


async def fetch_user_by_email(email: str) -> Optional[dict]:
    if not db_engine or not email:
        return None
    async with db_engine.connect() as conn:
        row = (await conn.execute(
            text("SELECT id, tenant_slug, email, password_hash, role, COALESCE(must_change_password, FALSE) AS must_change_password FROM users WHERE email = :email"),
            {"email": email.strip().lower()}
        )).first()
    return dict(row._mapping) if row else None


async def fetch_user_by_id(user_id: int) -> Optional[dict]:
    if not db_engine or not user_id:
        return None
    async with db_engine.connect() as conn:
        row = (await conn.execute(
            text("SELECT id, tenant_slug, email, password_hash, role, COALESCE(must_change_password, FALSE) AS must_change_password FROM users WHERE id = :id"),
            {"id": int(user_id)}
        )).first()
    return dict(row._mapping) if row else None

def hash_password_reset_token(raw_token: str) -> str:
    return hashlib.sha256((raw_token or "").encode("utf-8")).hexdigest()

async def create_password_reset_token(user: dict, requested_ip: str = "") -> str:
    if not db_engine or not user:
        return ""
    raw = secrets.token_urlsafe(32)
    token_hash = hash_password_reset_token(raw)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=max(5, PASSWORD_RESET_TOKEN_TTL_MINUTES))
    async with db_engine.begin() as conn:
        await conn.execute(
            text("""
                INSERT INTO password_reset_tokens (user_id, email, token_hash, expires_at, requested_ip)
                VALUES (:user_id, :email, :token_hash, :expires_at, :requested_ip)
            """),
            {
                "user_id": int(user["id"]),
                "email": (user.get("email") or "").strip().lower(),
                "token_hash": token_hash,
                "expires_at": expires_at,
                "requested_ip": (requested_ip or "")[:120],
            }
        )
    return raw


def tenant_bot_enabled(tenant: Optional[dict], page_settings: Optional[dict] = None) -> bool:
    """Check if bot is enabled for this tenant/page.

    Priority:
    1. page_settings.bot_enabled (if page_settings provided)
    2. tenant.settings.bot_enabled
    3. Default: True
    """
    # Check page-specific settings first
    if page_settings:
        page_bot_enabled = page_settings.get("bot_enabled")
        if page_bot_enabled is not None:
            return bool(page_bot_enabled)

    # Fallback to tenant settings
    settings = (tenant or {}).get("settings", {}) or {}
    return bool(settings.get("bot_enabled", True))


async def get_facebook_page_by_id(page_id: str, tenant_slug: str) -> Optional[dict]:
    """Obtiene una página de Facebook específica por page_id O ig_user_id y tenant_slug.

    Args:
        page_id: Puede ser el page_id (Facebook) o ig_user_id (Instagram)
        tenant_slug: Slug del tenant

    Returns:
        Datos de la página si se encuentra, None si no
    """
    if not db_engine or not page_id or not tenant_slug:
        return None

    async with db_engine.connect() as conn:
        # Buscar por page_id O por ig_user_id (para webhooks de Instagram)
        result = await conn.execute(
            text("""
                SELECT page_id, page_token, ig_user_id, page_name, page_settings
                FROM facebook_pages
                WHERE (page_id = :lookup_id OR ig_user_id = :lookup_id)
                  AND tenant_slug = :tenant
                LIMIT 1
            """),
            {"lookup_id": page_id, "tenant": tenant_slug}
        )
        row = result.first()

    if not row:
        return None

    return {
        "page_id": row[0],
        "page_token": row[1],
        "ig_user_id": row[2],
        "page_name": row[3],
        "page_settings": row[4] or {}
    }


async def get_active_facebook_page(tenant_slug: str) -> Optional[dict]:
    """Obtiene la página de Facebook activa para el tenant desde facebook_pages."""
    if not db_engine or not tenant_slug:
        return None

    async with db_engine.connect() as conn:
        result = await conn.execute(
            text("""
                SELECT page_id, page_token, ig_user_id, page_name, page_settings
                FROM facebook_pages
                WHERE tenant_slug = :tenant AND is_active = TRUE
                LIMIT 1
            """),
            {"tenant": tenant_slug}
        )
        row = result.first()

    if not row:
        return None

    return {
        "page_id": row[0],
        "page_token": row[1],
        "ig_user_id": row[2],
        "page_name": row[3],
        "page_settings": row[4] or {}
    }

def fb_tokens_from_tenant(t: dict | None) -> tuple[str, str, str]:
    """Obtiene credenciales de Meta para el tenant exclusivamente desde DB.

    DEPRECATED: Esta función lee de settings (modelo antiguo).
    Usar get_active_facebook_page() en su lugar para el modelo multi-tenant.

    Producción: ya no se usa fallback por variables de entorno para tokens/IDs.
    """
    s = (t or {}).get("settings", {}) or {}

    def _clean(val: Any) -> str:
        """Normalize token/id values coming from the DB."""
        raw = str(val or "").strip()
        if (raw.startswith('"') and raw.endswith('"')) or (raw.startswith("'") and raw.endswith("'")):
            raw = raw[1:-1].strip()
        return raw

    page_id = _clean(s.get("fb_page_id"))
    page_token = _clean(s.get("fb_page_token"))
    ig_user_id = _clean(s.get("ig_user_id"))
    ig_user_ids = []
    raw_list = s.get("ig_user_ids")
    if isinstance(raw_list, (list, tuple)):
        ig_user_ids = [_clean(v) for v in raw_list if _clean(v)]
    if not ig_user_id and ig_user_ids:
        ig_user_id = ig_user_ids[0]
    return page_id, page_token, ig_user_id

async def meta_send_text(page_token: str, recipient_id: str, text: str, platform: str = "facebook", messaging_type: str = "RESPONSE", tag: Optional[str] = None) -> dict:
    if not page_token:
        raise RuntimeError("Falta fb_page_token")
    safe_text = (text or "").strip()
    if not safe_text:
        raise RuntimeError("Falta texto para enviar a Meta")
    if len(safe_text) > 2000:
        safe_text = safe_text[:1997].rstrip() + "..."
    url = "https://graph.facebook.com/v20.0/me/messages"
    payload = {
        "recipient": {"id": recipient_id},
        "message": {"text": safe_text}
    }
    if messaging_type:
        payload["messaging_type"] = messaging_type
    if messaging_type == "MESSAGE_TAG" and tag:
        payload["tag"] = tag
    async with httpx.AsyncClient(timeout=10.0) as cx:
        r = await cx.post(url, params=_graph_params(page_token), json=payload)
        if r.status_code >= 400:
            error_text = (r.text or "").strip()
            log.error(
                "[META][SEND][%s] response=%s payload=%s",
                r.status_code,
                error_text,
                json.dumps(payload, ensure_ascii=False)
            )
            # Parse Facebook error message
            try:
                error_data = r.json()
                fb_error = error_data.get("error", {})
                error_message = fb_error.get("message", error_text)
                error_code = fb_error.get("code", r.status_code)

                # Provide user-friendly error messages
                if error_code == 100:
                    if "usuario" in error_message.lower() or "user" in error_message.lower():
                        raise RuntimeError("No se puede enviar el mensaje: el usuario ya no está disponible. Esto puede ocurrir si reconectaste la página de Facebook o si la conversación es muy antigua.")
                    raise RuntimeError(f"Error de Facebook: {error_message}")
                elif error_code == 10:
                    raise RuntimeError("No tienes permiso para enviar mensajes. Verifica que tu app tenga el permiso 'pages_messaging' aprobado.")
                elif error_code == 230:
                    raise RuntimeError("No puedes enviar mensajes después de 24 horas. Facebook solo permite responder dentro de las 24 horas del último mensaje del usuario.")
                elif error_code == 190:
                    raise RuntimeError("El token de Facebook ha expirado. Por favor, reconecta tu página de Facebook en Integraciones.")
                else:
                    raise RuntimeError(f"Error de Facebook ({error_code}): {error_message}")
            except (json.JSONDecodeError, RuntimeError) as e:
                if isinstance(e, RuntimeError):
                    raise
                raise RuntimeError(f"Error de Facebook ({r.status_code}): {error_text}")
        return r.json()


SEEN_META_EVENTS: "OrderedDict[str, dict]" = OrderedDict()
SEEN_META_MSGS: "OrderedDict[str, dict]" = OrderedDict()

# Anti-loop: Track recent messages per session to detect loops
RECENT_MESSAGES: "OrderedDict[str, list]" = OrderedDict()
MAX_RECENT_MESSAGES = 10
LOOP_DETECTION_THRESHOLD = 5  # If 5+ messages in 30 seconds, likely a loop
# Pausas de bot por conversación (en memoria)
PAUSED_SESSIONS: set[str] = set()
PARTICIPANT_PROFILE_CACHE: "OrderedDict[str, tuple[float, dict]]" = OrderedDict()
PARTICIPANT_PROFILE_TTL_SECONDS = 6 * 3600
PARTICIPANT_PROFILE_CACHE_MAX = 1000


def _seen_key(obj: str, owner: str, field: str, verb: str, cid: str) -> str:
    return "|".join([obj or "", owner or "", field or "", verb or "", cid or ""])


def meta_event_seen(key: str) -> bool:
    now = time.time()
    # Purga eventos caducos
    drop: list[str] = []
    for k, v in SEEN_META_EVENTS.items():
        if now - v["at"] > META_SEEN_TTL:
            drop.append(k)
    for k in drop:
        SEEN_META_EVENTS.pop(k, None)

    if key in SEEN_META_EVENTS:
        return True

    while len(SEEN_META_EVENTS) >= META_SEEN_MAX > 0:
        SEEN_META_EVENTS.popitem(last=False)

    SEEN_META_EVENTS[key] = {"at": now}
    return False


def meta_message_seen(mid: str) -> bool:
    if not mid:
        return False
    now = time.time()
    drop: list[str] = []
    for k, v in SEEN_META_MSGS.items():
        if now - v["at"] > META_SEEN_TTL:
            drop.append(k)
    for k in drop:
        SEEN_META_MSGS.pop(k, None)
    if mid in SEEN_META_MSGS:
        return True
    while len(SEEN_META_MSGS) >= META_SEEN_MAX > 0:
        SEEN_META_MSGS.popitem(last=False)
    SEEN_META_MSGS[mid] = {"at": now}
    return False


async def fb_reply_comment(page_token: str, comment_id: str, message: str) -> dict:
    if not (page_token and comment_id and message):
        raise RuntimeError("Faltan datos para reply FB")
    url = f"https://graph.facebook.com/v20.0/{comment_id}/comments"
    async with httpx.AsyncClient(timeout=10.0) as cx:
        r = await cx.post(url, params=_graph_params(page_token), data={"message": message})
        if r.status_code >= 400:
            log.error(f"[META][FEED] fb_reply_comment body: {r.text}")
            r.raise_for_status()
        return r.json()

async def ig_reply_comment(page_token: str, ig_comment_id: str, message: str) -> dict:
    if not (page_token and ig_comment_id and message):
        raise RuntimeError("Faltan datos para reply IG")
    url = f"https://graph.facebook.com/v20.0/{ig_comment_id}/replies"
    async with httpx.AsyncClient(timeout=10.0) as cx:
        r = await cx.post(url, params=_graph_params(page_token), data={"message": message})
        if r.status_code >= 400:
            log.error(f"[META][IG] ig_reply_comment body: {r.text}")
            r.raise_for_status()
        return r.json()

async def meta_private_reply_to_comment(page_id: str, page_token: str, comment_id: str, text: str) -> dict:
    if not (page_id and page_token and comment_id and text):
        raise RuntimeError("Faltan datos para private reply")
    url = f"https://graph.facebook.com/v20.0/{page_id}/messages"
    payload = {"recipient": {"comment_id": comment_id}, "message": {"text": text}}
    async with httpx.AsyncClient(timeout=10.0) as cx:
        r = await cx.post(url, params=_graph_params(page_token), json=payload)
        r.raise_for_status()
        return r.json()

def twilio_cfg_from_tenant(t: dict | None):
    s = (t or {}).get("settings", {}) or {}
    provider = (s.get("whatsapp_provider") or "").strip().lower()
    has_tenant_twilio = bool(s.get("twilio_account_sid") and s.get("twilio_auth_token"))

    if provider == "twilio":
        sid = s.get("twilio_account_sid")
        tok = s.get("twilio_auth_token")
        wa_from = s.get("twilio_whatsapp_from")
        sms_from = s.get("twilio_sms_from")
    elif has_tenant_twilio:
        sid = s.get("twilio_account_sid")
        tok = s.get("twilio_auth_token")
        wa_from = s.get("twilio_whatsapp_from")
        sms_from = s.get("twilio_sms_from")
    else:
        sid = tok = wa_from = sms_from = ""
    return sid, tok, wa_from, sms_from

def get_twilio_client_for_tenant(t: dict | None):
    sid, tok, _, _ = twilio_cfg_from_tenant(t)
    if not sid or not tok:
        return None
    return TwilioClient(sid, tok)

def meta_whatsapp_cfg_from_tenant(t: dict | None):
    s = (t or {}).get("settings", {}) or {}
    token = (
        s.get("meta_whatsapp_access_token")
        or s.get("whatsapp_cloud_access_token")
        or os.getenv("META_WHATSAPP_ACCESS_TOKEN", "")
    )
    phone_number_id = (
        s.get("meta_whatsapp_phone_number_id")
        or s.get("whatsapp_cloud_phone_number_id")
        or os.getenv("META_WHATSAPP_PHONE_NUMBER_ID", "")
    )
    return str(token or "").strip(), str(phone_number_id or "").strip()

async def meta_whatsapp_send_text(t: dict | None, to_e164_or_digits: str, text_out: str) -> dict:
    token, phone_number_id = meta_whatsapp_cfg_from_tenant(t)
    if not token or not phone_number_id:
        raise RuntimeError("Meta WhatsApp Cloud API no configurado")

    to_digits = clean_phone_for_wa(to_e164_or_digits)
    if not to_digits:
        raise RuntimeError("Destinatario WhatsApp inválido")

    payload = {
        "messaging_product": "whatsapp",
        "to": to_digits,
        "type": "text",
        "text": {"preview_url": True, "body": text_out[:MAX_MESSAGE_CONTENT_LENGTH]},
    }
    async with httpx.AsyncClient(timeout=12.0) as cx:
        resp = await cx.post(
            f"{META_WHATSAPP_GRAPH}/{phone_number_id}/messages",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json=payload,
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"Meta WhatsApp error HTTP {resp.status_code}: {resp.text[:500]}")
    return resp.json()

def build_system_for_tenant(tenant: Optional[dict], page_settings: Optional[dict] = None) -> str:
    """Construye el prompt del sistema personalizado para un tenant.

    Args:
        tenant: Tenant data with settings
        page_settings: Optional page-specific settings that override tenant settings
    """
    # Prefer page_settings over tenant settings for multi-page accounts
    s = page_settings or (tenant or {}).get("settings", {}) or {}

    # Soportar tanto brand_name como brand
    brand = s.get("brand_name") or s.get("brand") or (tenant or {}).get("name") or "esta marca"
    tone = s.get("tone", "cálido y directo")

    # Extraer configuraciones del tenant/page (soportar múltiples nombres de campos)
    policies = s.get("policies", "")
    hours = s.get("business_hours") or s.get("hours", "")
    products = s.get("products_description") or s.get("products", "")
    prices = s.get("prices", {})
    faq = s.get("faq", [])

    # Construir prompt base
    base = ZIA_SYSTEM_PROMPT.format(brand=brand)
    extras = [f"Contexto de negocio: {brand}. Tono: {tone}."]

    # Agregar información adicional si está disponible
    if policies:
        extras.append(f"Políticas: {policies}.")
    if hours:
        extras.append(f"Horarios: {hours}.")
    if products:
        extras.append(f"Oferta/servicios: {products}.")
    if prices and isinstance(prices, dict):
        price_txt = "; ".join(f"{k}: {v}" for k, v in prices.items())
        extras.append(f"Precios conocidos (orientativos): {price_txt}.")
    if faq:
        def fmt(item):
            if isinstance(item, dict):
                q = item.get("q", "")
                a = item.get("a", "")
                return f"Q: {q} | A: {a}"
            return str(item)
        faq_txt = " | ".join(fmt(x) for x in faq[:8])
        extras.append(f"FAQ internas (usa si aplica, concisas): {faq_txt}.")

    return (base + "\n" + " ".join(extras)).strip()

# ── Catálogo externo (por tenant) ─────────────────────────────────────
CATALOG_CACHE: Dict[str, dict] = {}
CATALOG_TTL_SECONDS = 300  # 5 minutos

async def fetch_stripe_catalog(tenant: dict) -> list[dict]:
    """Lee el catálogo interno directamente desde la cuenta Stripe Connect del tenant."""
    acct = _tenant_stripe_acct(tenant)
    if not acct:
        return []
    products = stripe.Product.list(active=True, limit=100, expand=["data.default_price"], stripe_account=acct)
    items: list[dict] = []
    for product in products.auto_paging_iter():
        default_price = getattr(product, "default_price", None)
        if isinstance(default_price, str):
            default_price = stripe.Price.retrieve(default_price, stripe_account=acct)
        amount = getattr(default_price, "unit_amount", None) if default_price else None
        currency = (getattr(default_price, "currency", "mxn") if default_price else "mxn").upper()
        price_display = f"${amount / 100:,.2f} {currency}" if amount is not None else ""
        images = getattr(product, "images", []) or []
        items.append({
            "name": getattr(product, "name", "") or "",
            "description": getattr(product, "description", "") or "",
            "product_id": product.id,
            "price_id": getattr(default_price, "id", "") if default_price else "",
            "price_display": price_display,
            "image": images[0] if images else None,
            "url": getattr(product, "url", None),
            "metadata": dict(getattr(product, "metadata", {}) or {}),
            "appointment": {
                "enabled": str((getattr(product, "metadata", {}) or {}).get("acidia_appointment_enabled") or "false").lower() == "true",
                "type": (getattr(product, "metadata", {}) or {}).get("acidia_appointment_type") or "",
                "duration_minutes": int((getattr(product, "metadata", {}) or {}).get("acidia_appointment_duration") or 30),
                "collect_fields": [field for field in str((getattr(product, "metadata", {}) or {}).get("acidia_appointment_fields") or "name,email").split(",") if field],
            },
            "raw": {"stripe": True},
        })
    return items


async def fetch_catalog_for_tenant(t: dict | None) -> list[dict]:
    s = (t or {}).get("settings", {}) or {}
    slug = (t or {}).get("slug", "")
    if not slug:
        return []
    from plan_entitlements import has_feature
    plan_key = s.get("plan_key") or "starter_web"
    shopify_entitled = has_feature(plan_key, "shopify")
    now = time.time()
    cached = CATALOG_CACHE.get(slug)
    if cached and (now - cached.get("at", 0)) < CATALOG_TTL_SECONDS:
        if cached.get("source") != "shopify" or shopify_entitled:
            return cached.get("items", []) or []

    shopify_available = bool(shopify_entitled and s.get("shopify_domain") and (s.get("shopify_storefront_token") or s.get("shopify_admin_token")))
    stripe_available = bool(_tenant_stripe_acct(t))
    selected_source = str(s.get("catalog_source") or ("shopify" if shopify_available else "stripe")).lower()
    # Si la fuente guardada se desconectó, utiliza la única fuente que siga disponible.
    if selected_source == "shopify" and not shopify_available and stripe_available:
        selected_source = "stripe"
    elif selected_source == "stripe" and not stripe_available and shopify_available:
        selected_source = "shopify"

    try:
        if selected_source == "shopify":
            if not shopify_available:
                return []
            items = await fetch_shopify_catalog(t)
        elif selected_source == "stripe":
            if not stripe_available:
                return []
            items = await fetch_stripe_catalog(t)
        else:
            items = []
        CATALOG_CACHE[slug] = {"at": now, "items": items, "source": selected_source}
        return items
    except Exception as e:
        log.error(f"{selected_source} catalog failed for {slug}: {type(e).__name__}: {e}")
        return cached.get("items", []) if cached and cached.get("source") == selected_source and (selected_source != "shopify" or shopify_entitled) else []

def summarize_catalog_for_prompt(items: list[dict], max_items: int = 14, max_desc: int = 120) -> str:
    if not items:
        return ""
    parts: list[str] = []
    for it in items[:max_items]:
        name = (it.get("name") or "").strip()
        pid  = (it.get("product_id") or "").strip()
        desc = (it.get("description") or "").strip()
        if len(desc) > max_desc:
            desc = desc[:max_desc - 1].rstrip() + "…"
        label = f"• {name} — {desc} ({pid})" if pid else f"• {name} — {desc}"
        parts.append(label)
    return ("Catálogo del cliente (resumen, usa como base para respuestas y links):\n" + "\n".join(parts)).strip()

def _match_catalog_item(user_text: str, items: list[dict]) -> dict | None:
    t = (user_text or "").lower()
    best = None
    best_score = 0.0
    for it in items or []:
        name = (it.get("name") or "").lower()
        desc = (it.get("description") or "").lower()
        pid  = (it.get("product_id") or "").lower()
        score = 0.0
        # coincidencias fuertes en nombre / id
        if name and name in t: score += 3.0
        if pid and pid in t: score += 2.5
        # coincidencias sueltas por palabras
        for w in filter(None, re.split(r"[^a-z0-9ñáéíóúü]+", name)[:6]):
            if len(w) >= 4 and w in t:
                score += 0.8
        if desc:
            for w in filter(None, re.split(r"[^a-z0-9ñáéíóúü]+", desc)[:6]):
                if len(w) >= 5 and w in t:
                    score += 0.4
        if score > best_score:
            best_score = score
            best = it
    return best if best_score >= 1.2 else None


def _find_top_products(query: str, items: list[dict], top_n: int = 3) -> list[dict]:
    """Devuelve hasta top_n productos del catálogo más relevantes para la query."""
    q = (query or "").lower()
    words = [w for w in re.split(r"[^a-z0-9ñáéíóúü]+", q) if len(w) >= 3]
    scored: list[tuple[float, dict]] = []
    for it in items:
        name = (it.get("name") or "").lower()
        desc = (it.get("description") or "").lower()
        score = 0.0
        for w in words:
            if w in name:
                score += 1.5
            elif w in desc:
                score += 0.5
        scored.append((score, it))
    scored.sort(key=lambda x: -x[0])
    top = [it for _, it in scored[:top_n]]
    # Si ninguno matcheó, devolver simplemente los primeros
    return top if top else items[:top_n]


def _format_product_card(item: dict) -> dict:
    """Convierte un item del catálogo al formato de tarjeta para el widget."""
    raw = item.get("raw") or {}
    return {
        "id": item.get("product_id", ""),
        "name": item.get("name", ""),
        "description": (item.get("description") or "")[:150],
        "price": item.get("price_display", ""),
        "image": item.get("image") or raw.get("image"),
        "url": item.get("url") or raw.get("url"),
    }


async def fetch_shopify_catalog(tenant: dict) -> list[dict]:
    """
    Obtiene productos desde Shopify.
    Soporta Admin REST API (shopify_admin_token) y Storefront GraphQL API (shopify_storefront_token).
    """
    s = (tenant or {}).get("settings", {}) or {}
    domain = (s.get("shopify_domain") or "").strip()
    if not domain:
        return []

    store_url = (s.get("shopify_store_url") or f"https://{domain}").rstrip("/")

    # ── Admin REST API (token de app instalada en la tienda) ──────────────────
    admin_token = (s.get("shopify_admin_token") or "").strip()
    if admin_token:
        api_url = f"https://{domain}/admin/api/2024-01/products.json?limit=50&fields=id,title,body_html,handle,images,variants"
        async with httpx.AsyncClient(timeout=8.0) as cx:
            r = await cx.get(api_url, headers={"X-Shopify-Access-Token": admin_token})
            if r.status_code != 200:
                log.error(f"Shopify Admin API error {r.status_code} for {domain}: {r.text[:300]}")
            r.raise_for_status()
            raw_products = r.json().get("products") or []

        products: list[dict] = []
        for p in raw_products:
            variant = (p.get("variants") or [{}])[0] or {}
            variant_id = str(variant.get("id") or "").strip()
            price_raw = variant.get("price", "")
            try:
                price_display = f"${float(price_raw):,.2f} MXN" if price_raw else ""
            except (ValueError, TypeError):
                price_display = price_raw
            image = ((p.get("images") or [{}])[0] or {}).get("src")
            handle = p.get("handle", "")
            import re as _re
            desc = _re.sub(r"<[^>]+>", " ", p.get("body_html") or "").strip()[:200]
            cart_url = f"{store_url}/cart/{variant_id}:1" if variant_id else None
            products.append({
                "name": p.get("title", ""),
                "description": desc,
                "product_id": str(p.get("id", "")),
                "price_id": "",
                "price_display": price_display,
                "image": image,
                "url": cart_url or (f"{store_url}/products/{handle}" if handle else None),
                "metadata": {"handle": handle, "source": "shopify_admin", "variant_id": variant_id, "cart_url": cart_url},
                "raw": p,
            })
        return products

    # ── Storefront GraphQL API (token público) ────────────────────────────────
    token = (s.get("shopify_storefront_token") or "").strip()
    if not token:
        return []

    query = """
    {
      products(first: 50) {
        edges {
          node {
            id
            title
            description
            handle
            images(first: 1) { edges { node { url altText } } }
            variants(first: 1) {
              edges { node { id price { amount currencyCode } } }
            }
          }
        }
      }
    }
    """
    api_url = f"https://{domain}/api/2024-01/graphql.json"
    async with httpx.AsyncClient(timeout=8.0) as cx:
        r = await cx.post(
            api_url,
            json={"query": query},
            headers={
                "X-Shopify-Storefront-Access-Token": token,
                "Content-Type": "application/json",
            },
        )
        r.raise_for_status()
        data = r.json()

    products = []
    edges = (data.get("data") or {}).get("products", {}).get("edges") or []

    for edge in edges:
        node = edge.get("node") or {}
        var_edges = (node.get("variants") or {}).get("edges") or []
        variant = ((var_edges[0] or {}).get("node") or {}) if var_edges else {}
        variant_gid = str(variant.get("id") or "")
        variant_id = variant_gid.rsplit("/", 1)[-1] if variant_gid else ""
        price_info = variant.get("price") or {}
        amount = price_info.get("amount", "")
        currency = price_info.get("currencyCode", "MXN")
        try:
            price_display = f"${float(amount):,.2f} {currency}" if amount else ""
        except (ValueError, TypeError):
            price_display = f"{amount} {currency}".strip() if amount else ""

        img_edges = (node.get("images") or {}).get("edges") or []
        image = (img_edges[0].get("node") or {}).get("url") if img_edges else None

        handle = node.get("handle", "")
        product_url = f"{store_url}/products/{handle}" if handle else None
        cart_url = f"{store_url}/cart/{variant_id}:1" if variant_id else None

        products.append({
            "name": node.get("title", ""),
            "description": (node.get("description") or "")[:200],
            "product_id": node.get("id", ""),
            "price_id": "",
            "price_display": price_display,
            "image": image,
            "url": cart_url or product_url,
            "metadata": {"handle": handle, "source": "shopify", "variant_id": variant_id, "cart_url": cart_url},
            "raw": node,
        })

    return products

async def _create_checkout_for_item(t: dict | None, item: dict, qty: int = 1, mode: str = "payment", appointment_hold_event_id: str = "") -> dict:
    metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    source = str(metadata.get("source") or "")
    variant_id = str(metadata.get("variant_id") or "").strip()
    cart_url = str(metadata.get("cart_url") or "").strip()
    if source.startswith("shopify") and (cart_url or variant_id):
        if not cart_url:
            store_url = (((t or {}).get("settings") or {}).get("shopify_store_url") or "").rstrip("/")
            domain = (((t or {}).get("settings") or {}).get("shopify_domain") or "").strip()
            store_url = store_url or (f"https://{domain}" if domain else "")
            cart_url = f"{store_url}/cart/{variant_id}:{max(1, int(qty))}" if store_url and variant_id else ""
        else:
            cart_url = re.sub(r":\d+($|[?])", f":{max(1, int(qty))}\\1", cart_url)
        if cart_url:
            return {"id": f"shopify_cart_{variant_id or 'item'}", "url": cart_url, "mode": "shopify_cart"}

    acct = _tenant_stripe_acct(t)
    if not acct:
        raise HTTPException(400, "Tenant no tiene Stripe conectado (stripe_acct)")
    price_id = (item.get("price_id") or "").strip()
    product_id = (item.get("product_id") or "").strip()
    if not price_id and product_id:
        try:
            prod = stripe.Product.retrieve(product_id, expand=["default_price"], stripe_account=acct)
            dp = getattr(prod, "default_price", None)
            price_id = getattr(dp, "id", "") if dp else ""
        except Exception as e:
            log.error(f"Stripe Product.retrieve error: {e}")
            raise HTTPException(400, "Producto sin price válido")
    if not price_id:
        raise HTTPException(400, "No hay price_id para el producto")
    try:
        kwargs = dict(
            mode=mode,
            line_items=[{"price": price_id, "quantity": max(1, int(qty))}],
            success_url=f"{SITE_URL}/pago-exitoso?sid={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{SITE_URL}/pago-cancelado",
            metadata={
                "tenant": (t or {}).get("slug", "public"),
                "product_id": product_id or None,
                "appointment_hold_event_id": appointment_hold_event_id or "",
                "appointment_type": str((metadata.get("acidia_appointment_type") or "") if appointment_hold_event_id else "")[:200],
            },
            stripe_account=acct,
        )
        if mode == "payment":
            kwargs["customer_creation"] = "always"

        session = stripe.checkout.Session.create(**kwargs)


    except Exception as e:
        log.error(f"Stripe checkout.Session.create error: {e}")
        raise HTTPException(502, "No se pudo crear la sesión de pago")
    return {"id": session.id, "url": session.url}

def build_messages_with_history(sid: str, system_prompt: str, max_pairs: int = CHAT_MAX_HISTORY_PAIRS) -> list[dict]:
    convo = MESSAGES.get(sid, [])
    recent = convo[-2*max_pairs:]
    history = [{"role": m["role"], "content": m["content"]} for m in recent]
    return [{"role": "system", "content": system_prompt}] + history

def suggest_ui_for_text(user_text: str, tenant: Optional[dict]) -> dict:
    text_ = (user_text or "").lower()
    chips = []
    if any(w in text_ for w in ["reserva", "reservar", "booking"]):
        chips += ["Hacer reserva"]
    if any(w in text_ for w in ["precio", "tarifa", "cotiza", "costo"]):
        chips += ["Ver tarifas", "Solicitar cotización"]
    if not chips:
        chips = ["Probar funciones", "Integraciones", "Contactar por WhatsApp"]
    wa_num = clean_phone_for_wa((tenant or {}).get("whatsapp"))
    wa_link = f"https://wa.me/{wa_num}" if wa_num else None
    show_bubble = any(w in text_ for w in ["whatsapp", "wasap", "contacto", "contact"])
    if show_bubble:
        chips = [c for c in chips if "whats" not in c.lower()]
    return {
        "chips": chips,
        "whatsapp": wa_link if show_bubble and wa_link else None,
        "showWhatsAppBubble": bool(show_bubble and wa_link),
    }

# ── Endpoints utilitarios ──────────────────────────────────────────────
@app.get("/health")
async def health():
    return {"ok": True, "mode": "mock" if USE_MOCK else "real"}

# DB healthcheck (admin-only)
@app.get("/db/health", dependencies=[Depends(require_admin)])
async def db_health():
    if not db_engine:
        return {"ok": False, "configured": False, "message": "DATABASE_URL no configurado o DB no inicializada"}
    try:
        async with db_engine.connect() as conn:
            # ping
            pong = (await conn.execute(text("SELECT 1"))).scalar_one()
            # check tables existence
            row = (await conn.execute(text(
                "SELECT "
                "  to_regclass('public.tenants') IS NOT NULL AS tenants, "
                "  to_regclass('public.leads')   IS NOT NULL AS leads, "
                "  to_regclass('public.events')  IS NOT NULL AS events"
            ))).first()
        return {
            "ok": True,
            "configured": True,
            "ping": (pong == 1),
            "tables": {"tenants": bool(row.tenants), "leads": bool(row.leads), "events": bool(row.events)}
        }
    except Exception as e:
        log.error(f"DB healthcheck failed: {e}")
        return {"ok": False, "configured": True, "error": str(e)}

@app.post("/v1/tenants", dependencies=[Depends(require_admin)])
async def upsert_tenant(body: TenantIn):
    if not db_engine:
        raise HTTPException(503, "Database not configured")
    async with db_engine.begin() as conn:
        row = (await conn.execute(
            text("""
                INSERT INTO tenants (slug, name, whatsapp, settings)
                VALUES (:slug, :name, :whatsapp, CAST(:settings AS JSONB))
                ON CONFLICT (slug) DO UPDATE
                  SET name = EXCLUDED.name,
                      whatsapp = EXCLUDED.whatsapp,
                      settings = EXCLUDED.settings,
                      updated_at = NOW()
                RETURNING id, slug, name, whatsapp, settings
            """),
            {"slug": body.slug, "name": body.name, "whatsapp": body.whatsapp, "settings": json.dumps(body.settings)}
        )).first()
    return dict(row._mapping)

@app.get("/v1/widget/bootstrap")
async def widget_bootstrap(tenant: str):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    if not db_engine:
        # Modo sin DB: entregar algo básico
        return {
            "tenant": {"slug": tenant, "name": tenant or "zIA", "whatsapp": None, "settings": {}},
            "ui": {"suggestions": ["Probar funciones","Integraciones","Contactar por WhatsApp"]}
        }
    async with db_engine.connect() as conn:
        t = (await conn.execute(
            text("SELECT id, slug, name, whatsapp, settings FROM tenants WHERE slug=:slug"),
            {"slug": tenant}
        )).first()
    if not t:
        raise HTTPException(404, f"Tenant '{tenant}' no encontrado")
    tenant_obj = dict(t._mapping)
    # Pre-carga de catálogo para que el frontend pueda mostrar chips/estado si quiere
    try:
        items = await fetch_catalog_for_tenant(tenant_obj)
        has_catalog = bool(items)
    except Exception:
        has_catalog = False
    settings = tenant_obj.get("settings") or {}
    widget_chips = settings.get("widget_chips")
    if not widget_chips:
        widget_chips = []
        if has_catalog:
            widget_chips.append("Ver catálogo")
        widget_chips.append("Solicitar cotización")
        if tenant_obj.get("whatsapp"):
            widget_chips.append("Contactar por WhatsApp")
        if not widget_chips:
            widget_chips = ["Solicitar cotización", "Más información"]
    # Este endpoint es público: nunca exponer credenciales de integraciones al widget.
    tenant_obj["settings"] = sanitize_public_data(settings)
    return {
        "tenant": tenant_obj,
        "ui": {
            "suggestions": widget_chips
        },
        "catalog": {"present": has_catalog}
    }

@app.options("/v1/chat/stream")
async def options_stream():
    return Response(status_code=204)

@app.options("/v1/widget/bootstrap")
async def options_bootstrap():
    return Response(status_code=204)

@app.options("/v1/events")
async def options_events():
    return Response(status_code=204)

# ── Chat sin streaming ─────────────────────────────────────────────────
async def generate_answer(messages: list[dict], tenant_slug: str = "") -> str:
    if USE_MOCK:
        last = next((m for m in reversed(messages) if m["role"] == "user"), {"content": ""})
        return f"(mock) Recibí: {last['content']}"
    try:
        resp = await tracked_chat_completion(tenant_slug, messages)
        return resp.choices[0].message.content or ""
    except OpenAIError as e:
        log.error(f"OpenAI error: {e}")
        raise HTTPException(status_code=502, detail="AI service error")

@app.post("/v1/chat", response_model=ChatOut)
async def chat(input: ChatIn, request: Request, tenant: str = Query(default="")):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    t = await fetch_tenant(tenant)
    if tenant and not t:
        raise HTTPException(404, "Tenant no encontrado")

    key = f"{tenant or 'public'}:{get_client_ip(request)}"
    if is_rate_limited(key):
        raise HTTPException(status_code=429, detail="Too many requests")
    sid = ensure_session(input.sessionId)
    add_message(sid, "user", input.message)
    asyncio.create_task(store_event(tenant or "public", sid, "msg_in", {"text": (input.message or "")[:MAX_TEXT_LENGTH]}))
    asyncio.create_task(log_message(tenant or "public", sid, "web", "in", input.message or "", author="user"))
    if t and not tenant_bot_enabled(t):
        off_msg = ((t.get("settings") or {}).get("bot_off_message") or "El asistente está en pausa. Escríbenos por WhatsApp o email y te respondemos.")
        add_message(sid, "assistant", off_msg)
        asyncio.create_task(log_message(tenant or "public", sid, "web", "out", off_msg, author="assistant"))
        return ChatOut(sessionId=sid, answer=off_msg)
    catalog_items = await fetch_catalog_for_tenant(t)
    catalog_summary = summarize_catalog_for_prompt(catalog_items)
    system_prompt = build_system_for_tenant(t)
    if catalog_summary:
        system_prompt = f"{system_prompt}\n\n{catalog_summary}"
    messages = build_messages_with_history(sid, system_prompt)
    answer = await generate_answer(messages, tenant)
    add_message(sid, "assistant", answer)
    asyncio.create_task(store_event(tenant or "public", sid, "msg_out", {"text": answer[:MAX_TEXT_LENGTH]}))
    asyncio.create_task(log_message(tenant or "public", sid, "web", "out", answer, author="assistant"))
    return ChatOut(sessionId=sid, answer=answer)

# ── Eventos (analytics) ────────────────────────────────────────────────
@app.post("/v1/events")
async def track_event(body: EventIn, request: Request, tenant: str = Query(default="")):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    etype = (body.type or "").strip().lower()
    if not etype:
        raise HTTPException(400, "Missing event type")
    sid = ensure_session(body.sessionId)
    if not db_engine:
        log.info(f"[event][no-db] tenant={tenant} sid={sid} type={etype} payload={body.payload}")
        return {"ok": True, "stored": False}
    async with db_engine.begin() as conn:
        await conn.execute(
            text("""INSERT INTO events (tenant_slug, session_id, type, payload)
                    VALUES (:tenant, :sid, :type, CAST(:payload AS JSONB))"""),
            {"tenant": tenant or "public", "sid": sid, "type": etype, "payload": json.dumps(body.payload or {})}
        )
    return {"ok": True, "stored": True}

# ── Meta Webhooks: GET verify + POST events ────────────────────────────

@app.get("/v1/meta/webhook")
async def meta_webhook_verify(
    hub_mode: str = Query(alias="hub.mode", default=""),
    hub_verify_token: str = Query(alias="hub.verify_token", default=""),
    hub_challenge: str = Query(alias="hub.challenge", default="")
):
    """Verifica el webhook de Meta durante la configuración."""
    token = os.getenv("META_VERIFY_TOKEN", "")

    if not token:
        log.error("META_VERIFY_TOKEN no configurado")
        raise HTTPException(status_code=500, detail="Server misconfiguration")

    if hub_mode == "subscribe" and hub_verify_token and hub_verify_token == token:
        log.info("✅ Meta webhook verificado exitosamente")
        return Response(hub_challenge, media_type="text/plain")

    log.warning(f"❌ Verificación de Meta fallida: mode={hub_mode}, token_match={hub_verify_token == token}")
    raise HTTPException(status_code=403, detail="Verification failed")

def _validate_meta_signature(request: Request, body: bytes) -> bool:
    """Valida la firma X-Hub-Signature-256 de Meta para webhooks.
    Prueba con ambos secretos: Facebook y Instagram."""

    # Obtener ambos secretos
    fb_secret = os.getenv("META_APP_SECRET", "").strip()
    ig_secret = os.getenv("META_INSTAGRAM_APP_SECRET", "").strip()

    if not fb_secret and not ig_secret:
        log.error("Webhook de Meta rechazado: no hay META_APP_SECRET configurado")
        return False

    signature = request.headers.get("X-Hub-Signature-256", "")
    if not signature:
        log.warning("Webhook de Meta sin X-Hub-Signature-256")
        return False

    try:
        # La firma viene como "sha256=<hash>"
        if not signature.startswith("sha256="):
            log.warning(f"Firma no empieza con sha256=, recibido: {signature[:20]}")
            return False

        expected_hash = signature[7:]  # Remueve "sha256="

        # Intentar con el secreto de Facebook
        if fb_secret:
            computed_hash_fb = hmac.new(
                fb_secret.encode("utf-8"),
                body,
                hashlib.sha256
            ).hexdigest()

            if hmac.compare_digest(expected_hash, computed_hash_fb):
                log.info("✅ Firma válida (Facebook App Secret)")
                return True

        # Intentar con el secreto de Instagram
        if ig_secret:
            computed_hash_ig = hmac.new(
                ig_secret.encode("utf-8"),
                body,
                hashlib.sha256
            ).hexdigest()

            if hmac.compare_digest(expected_hash, computed_hash_ig):
                log.info("✅ Firma válida (Instagram App Secret)")
                return True

        # Si ninguno funcionó, loguear detalles
        log.warning("Firma de Meta inválida")
        return False

    except Exception as e:
        log.error(f"Error validando firma de Meta: {e}")
        return False

@app.post("/v1/meta/webhook")
async def meta_webhook_events(
    request: Request,
    payload: Dict[str, Any] = Body(...),
    tenant: str = Query(default=""),
):
    rid = f"meta-{uuid.uuid4().hex[:8]}"

    # Validar firma de Meta (intenta con Facebook e Instagram App Secrets)
    body = await request.body()
    if not _validate_meta_signature(request, body):
        raise HTTPException(403, "Invalid signature")

    try:
        obj = payload.get("object")
        if obj not in {"page", "instagram", "whatsapp_business_account"}:
            log.debug(f"[{rid}] object no soportado: {obj}")
            return {"ok": True}

        for entry in payload.get("entry", []):
            if obj == "whatsapp_business_account":
                for ch in entry.get("changes", []) or []:
                    value = (ch.get("value") or {}) if isinstance(ch.get("value"), dict) else {}
                    metadata = value.get("metadata") or {}
                    phone_number_id = str(metadata.get("phone_number_id") or "")
                    # Resolve tenant by phone_number_id so a shared webhook cannot
                    # route one customer's WhatsApp messages into another tenant.
                    tenant_slug = await resolve_tenant_by_whatsapp_phone_id(phone_number_id)
                    t = await fetch_tenant(tenant_slug) if tenant_slug else None
                    if not tenant_slug:
                        # Legacy per-tenant webhook URLs may include a tenant query param.
                        # Accept that fallback only when its configured phone ID matches.
                        fallback_slug = (tenant or os.getenv("PUBLIC_WHATSAPP_TENANT", "")).strip()
                        if fallback_slug and valid_slug(fallback_slug):
                            fallback_tenant = await fetch_tenant(fallback_slug)
                            _, fallback_phone_id = meta_whatsapp_cfg_from_tenant(fallback_tenant)
                            if fallback_phone_id == phone_number_id:
                                tenant_slug, t = fallback_slug, fallback_tenant
                    if not tenant_slug or not t:
                        log.warning(f"[{rid}] WhatsApp Cloud phone_number_id sin tenant asociado: {phone_number_id}")
                        continue
                    for msg in value.get("messages", []) or []:
                        mid = str(msg.get("id") or "")
                        if meta_message_seen(mid):
                            continue

                        from_raw = str(msg.get("from") or "")
                        msg_type = str(msg.get("type") or "")
                        body_txt = ""
                        if msg_type == "text":
                            body_txt = str(((msg.get("text") or {}).get("body")) or "").strip()
                        elif msg_type:
                            body_txt = f"[{msg_type}]"
                        if not from_raw or not body_txt:
                            continue

                        sid = ensure_session(f"wa_cloud:{tenant_slug}:{from_raw}")
                        add_message(sid, "user", body_txt)
                        asyncio.create_task(store_event(
                            tenant_slug, sid, "whatsapp_cloud_in",
                            {"from": from_raw, "text": body_txt, "phone_number_id": phone_number_id},
                        ))
                        asyncio.create_task(log_message(
                            tenant_slug, sid, "whatsapp_cloud", "in", body_txt,
                            author=from_raw, payload={"message_id": mid, "phone_number_id": phone_number_id},
                        ))

                        ml_approval_reply = await handle_mercadolibre_approval_command(tenant_slug, from_raw, body_txt)
                        if ml_approval_reply:
                            add_message(sid, "assistant", ml_approval_reply)
                            await meta_whatsapp_send_text(t, from_raw, ml_approval_reply)
                            asyncio.create_task(log_message(tenant_slug, sid, "whatsapp_cloud", "out", ml_approval_reply, author="bot"))
                            continue

                        if is_session_paused(sid):
                            log.info(f"[{rid}] WhatsApp Cloud bot pausado para {sid}")
                            continue
                        if t and not tenant_bot_enabled(t):
                            log.info(f"[{rid}] WhatsApp Cloud bot apagado para tenant={tenant_slug}")
                            continue

                        answer = await handle_booking_flow_wa(sid, body_txt, t, tenant_slug)
                        if answer is None:
                            catalog_items = await fetch_catalog_for_tenant(t)
                            catalog_summary = summarize_catalog_for_prompt(catalog_items)
                            system_prompt = build_system_for_tenant(t)
                            if catalog_summary:
                                system_prompt = f"{system_prompt}\n\n{catalog_summary}"
                            messages_ctx = build_messages_with_history(sid, system_prompt)
                            try:
                                answer = await generate_answer(messages_ctx, tenant_slug)
                            except Exception as e:
                                log.warning(f"[{rid}] WhatsApp Cloud LLM error: {e}")
                                answer = "Gracias por escribir. Te atiendo enseguida."

                        add_message(sid, "assistant", answer)
                        asyncio.create_task(store_event(
                            tenant_slug, sid, "whatsapp_cloud_out",
                            {"to": from_raw, "text": answer[:MAX_TEXT_LENGTH]},
                        ))
                        asyncio.create_task(log_message(
                            tenant_slug, sid, "whatsapp_cloud", "out", answer,
                            author="bot", payload={"phone_number_id": phone_number_id},
                        ))

                        try:
                            await meta_whatsapp_send_text(t, from_raw, answer)
                        except Exception as e:
                            log.error(f"[{rid}] WhatsApp Cloud send error tenant={tenant_slug} to={from_raw}: {e}")

                continue

            owner_id = str(entry.get("id", ""))  # page_id o ig_user_id
            log.info(
                f"[{rid}] obj={obj} owner={owner_id} changes={len(entry.get('changes', []) or [])} "
                f"msgs={len(entry.get('messaging', []) or [])}"
            )

            candidate_ids: list[str] = [owner_id]
            # Para DMs, intentar también con el ID del destinatario/remitente (IG usa recipient como business ID)
            for msg in entry.get("messaging", []) or []:
                for key in ("recipient", "sender"):
                    cid = str((msg.get(key) or {}).get("id", ""))
                    if cid:
                        candidate_ids.append(cid)

            # Para cambios (comentarios), revisar page_id e instagram_business_account.id
            for ch in entry.get("changes", []) or []:
                value = (ch.get("value") or {}) if isinstance(ch.get("value"), dict) else {}
                page_id_from_value = str(value.get("page_id", ""))
                if page_id_from_value:
                    candidate_ids.append(page_id_from_value)
                ig_biz = value.get("instagram_business_account")
                if isinstance(ig_biz, dict):
                    ig_id = str(ig_biz.get("id", ""))
                    if ig_id:
                        candidate_ids.append(ig_id)
                author = value.get("from")
                if isinstance(author, dict):
                    author_id = str(author.get("id", ""))
                    if author_id:
                        candidate_ids.append(author_id)

            tenant_slug = ""
            for cid in dict.fromkeys(filter(None, candidate_ids)):
                tenant_slug = await resolve_tenant_by_page_or_ig_id(cid)
                if tenant_slug:
                    break

            if not tenant_slug:
                fallback_slug = META_DEFAULT_TENANT
                tenant_slug = fallback_slug or "public"
                log.warning(
                    f"[{rid}] owner_id {owner_id} no mapea a tenant; fallback={tenant_slug}; "
                    f"candidates={','.join(dict.fromkeys(filter(None, candidate_ids))).strip() or '-'}"
                )

            t = await fetch_tenant(tenant_slug)

            # Obtener página específica desde facebook_pages basándose en el owner_id del webhook
            # Esto asegura que usamos el token correcto para la página que recibió el mensaje
            webhook_page = None
            if owner_id:
                webhook_page = await get_facebook_page_by_id(owner_id, tenant_slug)

            # Si no encontramos la página por owner_id, usar la página activa como fallback
            if not webhook_page:
                webhook_page = await get_active_facebook_page(tenant_slug)

            page_settings = {}
            if webhook_page:
                page_id = webhook_page["page_id"]
                page_token = webhook_page["page_token"]
                ig_user_id = webhook_page["ig_user_id"] or ""
                page_settings = webhook_page.get("page_settings", {}) or {}
                log.info(f"[{rid}] Using page: {webhook_page.get('page_name')} (ID: {page_id})")
                log.info(f"[{rid}] Page settings: brand={page_settings.get('brand', 'N/A')}, products={page_settings.get('products', 'N/A')[:50]}...")
            else:
                # Fallback: leer desde settings (modelo antiguo)
                page_id, page_token, ig_user_id = fb_tokens_from_tenant(t)
                # Fallback: si no hay page_id en settings/env, usar owner_id
                if not page_id and owner_id:
                    page_id = owner_id

            bot_active = tenant_bot_enabled(t, page_settings=page_settings)

            # Messenger / IG DMs (igual a como lo tenías)
            for m in entry.get("messaging", []):
                sender_id = str(m.get("sender", {}).get("id", ""))
                recipient_id_event = str(m.get("recipient", {}).get("id", ""))
                msg = m.get("message", {})
                business_ids = {x for x in (page_id, ig_user_id) if x}

                # DEBUG: Log completo del mensaje para diagnosticar
                log.info(f"[{rid}] DM received - obj={obj}, sender={sender_id}, recipient={recipient_id_event}, page_id={page_id}, ig_user_id={ig_user_id}, business_ids={business_ids}")

                mid = str(msg.get("mid", ""))
                if meta_message_seen(mid):
                    log.debug(f"[{rid}] DM dedupe mid={mid}")
                    continue
                if msg.get("is_echo"):
                    continue
                if sender_id and sender_id in business_ids:
                    log.debug(
                        f"[{rid}] DM skip: mensaje propio sender={sender_id} recipient={recipient_id_event}"
                    )
                    continue

                # PROTECCIÓN ANTI-LOOP: Detectar si el mensaje viene de otra cuenta de negocio
                # Verificar si el sender_id es un IG User ID o Page ID de otro tenant
                if sender_id and db_engine:
                    async with db_engine.connect() as conn:
                        result = await conn.execute(
                            text("""
                                SELECT tenant_slug, page_name
                                FROM facebook_pages
                                WHERE page_id = :sender_id OR ig_user_id = :sender_id
                                LIMIT 1
                            """),
                            {"sender_id": sender_id}
                        )
                        sender_page = result.mappings().first()

                        if sender_page:
                            log.warning(
                                f"[{rid}] 🚫 DM LOOP DETECTED: sender={sender_id} pertenece a "
                                f"{sender_page['page_name']} (tenant={sender_page['tenant_slug']}). "
                                f"Ignorando para evitar loop infinito."
                            )
                            continue
                text_in = (msg.get("text") or "").strip()
                if not text_in:
                    continue

                # PROTECCIÓN ANTI-LOOP: Detectar patrones de mensajes rápidos (posible loop)
                session_key = f"{tenant_slug}:{sender_id}"
                now = time.time()

                if session_key not in RECENT_MESSAGES:
                    RECENT_MESSAGES[session_key] = []

                # Limpiar mensajes antiguos (más de 30 segundos)
                RECENT_MESSAGES[session_key] = [
                    ts for ts in RECENT_MESSAGES[session_key]
                    if now - ts < 30
                ]

                # Agregar timestamp actual
                RECENT_MESSAGES[session_key].append(now)

                # Si hay muchos mensajes en poco tiempo, es un loop
                if len(RECENT_MESSAGES[session_key]) >= LOOP_DETECTION_THRESHOLD:
                    log.error(
                        f"[{rid}] 🚨 LOOP DETECTION: {len(RECENT_MESSAGES[session_key])} mensajes "
                        f"en 30 segundos desde sender={sender_id}. IGNORANDO para evitar loop."
                    )
                    # Limpiar el tracking para evitar acumulación
                    RECENT_MESSAGES[session_key] = []
                    continue

                # Limpiar entradas antiguas del OrderedDict
                if len(RECENT_MESSAGES) > 1000:
                    for _ in range(100):
                        RECENT_MESSAGES.popitem(last=False)

                participant_id = sender_id or recipient_id_event
                if participant_id in business_ids and recipient_id_event and recipient_id_event not in business_ids:
                    participant_id = recipient_id_event
                if participant_id in business_ids and sender_id and sender_id not in business_ids:
                    participant_id = sender_id
                if not participant_id or participant_id in business_ids:
                    log.warning(
                        f"[{rid}] DM skip: sin recipient id slug={tenant_slug} owner={owner_id} "
                        f"obj={obj} sender={sender_id} recipient={recipient_id_event}"
                    )
                    continue
                sid = ensure_session(f"fb:{tenant_slug}:{participant_id}")
                add_message(sid, "user", text_in)
                channel_label = "instagram_dm" if obj == "instagram" else "facebook_dm"
                platform = "instagram" if obj == "instagram" else "facebook"
                participant_profile = await fetch_meta_participant_profile(page_token, participant_id, platform)
                message_payload = {
                    "from": sender_id,
                    "participant_id": participant_id,
                    "participant_profile": participant_profile,
                }
                asyncio.create_task(store_event(tenant_slug, sid, f"{obj}_in", {"text": text_in, **message_payload}))
                asyncio.create_task(log_message(tenant_slug, sid, channel_label, "in", text_in, author=sender_id, payload=message_payload, page_id=page_id))

                # Si la conversación está pausada, no responder automáticamente
                if is_session_paused(sid):
                    log.info(f"[{rid}] bot pausado para {sid}, no responde auto")
                    continue

                if not bot_active:
                    log.debug(f"[{rid}] bot off, no auto-reply slug={tenant_slug}")
                    continue

                # ── Flujos completos (mismo comportamiento que WhatsApp) ──────────
                text_dm = text_in.lower()
                wa_url = tenant_whatsapp_url(t)
                answer = None

                # 1) Fast-path: intención de compra por plan (starter/meta)
                if any(k in text_dm for k in ["compr", "compra", "pagar", "pago", "checkout", "suscrib"]) and \
                        ("starter" in text_dm or "meta" in text_dm):
                    plan = "starter" if "starter" in text_dm else "meta"
                    try:
                        prices = _tenant_stripe_prices(t)
                        if plan not in prices:
                            prices = await ensure_prices_for_tenant(t)
                        price_id = prices[plan]
                        _sess = await _create_checkout_for_any(t, price_id=price_id, qty=1, mode="subscription")
                        answer = f"Listo ✅ Aquí tienes tu enlace para suscribirte al plan {plan.title()}: {_sess['url']}"
                        asyncio.create_task(store_event(tenant_slug, sid, "checkout_link_out", {"plan": plan, "url": _sess["url"]}))
                    except Exception as e:
                        log.warning(f"[{rid}] meta checkout plan falló: {e}")

                # 2) Flujo de citas (Google Calendar)
                if answer is None:
                    answer = await handle_booking_flow_wa(sid, text_in, t, tenant_slug)

                product_image_url: str | None = None
                carousel_elements: list = []

                # 3) Catálogo + LLM + detalles de producto
                if answer is None:
                    catalog_items = await fetch_catalog_for_tenant(t)
                    catalog_summary = summarize_catalog_for_prompt(catalog_items)
                    system_prompt = build_system_for_tenant(t, page_settings=page_settings)
                    if catalog_summary:
                        system_prompt = f"{system_prompt}\n\n{catalog_summary}"
                    messages_ctx = build_messages_with_history(sid, system_prompt)
                    try:
                        client_rt = client.with_options(timeout=12.0)
                        resp = await tracked_chat_completion(tenant_slug, messages_ctx, timeout=12.0)
                        answer = resp.choices[0].message.content or "Gracias por escribir. Te atiendo enseguida."
                    except Exception as e:
                        log.warning(f"[{rid}] meta LLM error: {e}")
                        answer = "Gracias por escribir. Te atiendo enseguida."

                    if catalog_items:
                        answer_lc = answer.lower()
                        top_products = _find_top_products(f"{text_in} {answer}", catalog_items, top_n=5)
                        mentioned = [p for p in top_products if (p.get("name") or "").lower() in answer_lc]
                        if mentioned:
                            import re as _re
                            answer = _re.sub(
                                r"[.!]?\s*(también\s+puedo\s+ayudarte\s+a\s+(cotizarlo|agendar\s+una?\s+demo)[^.!?]*[.!?]?)",
                                "", answer, flags=_re.IGNORECASE,
                            ).strip()

                            if obj != "instagram":  # Facebook Messenger (obj == "page")
                                # Messenger: carrusel con imagen, precio y botones
                                for p in mentioned[:10]:
                                    raw = p.get("raw") or {}
                                    variants = (raw.get("variants") or [])[:1]
                                    store_url = (p.get("url") or "").rsplit("/products/", 1)[0]
                                    variant_id = (variants[0] if variants else {}).get("id")
                                    cart_url = f"{store_url}/cart/{variant_id}:1" if variant_id and store_url else None
                                    subtitle = (p.get("price_display") or "")[:80]
                                    elem: dict = {"title": (p.get("name") or "")[:80]}
                                    if subtitle:
                                        elem["subtitle"] = subtitle
                                    if p.get("image"):
                                        elem["image_url"] = p["image"]
                                    buttons = []
                                    if p.get("url"):
                                        buttons.append({"type": "web_url", "url": p["url"], "title": "Ver producto"})
                                    if cart_url:
                                        buttons.append({"type": "web_url", "url": cart_url, "title": "🛒 Agregar al carrito"})
                                    if buttons:
                                        elem["buttons"] = buttons[:3]
                                    carousel_elements.append(elem)
                            else:
                                # Instagram DMs: texto + imagen (no soporta Generic Template)
                                extra_lines = []
                                for p in mentioned:
                                    raw = p.get("raw") or {}
                                    variants = (raw.get("variants") or [])[:3]
                                    store_url = (p.get("url") or "").rsplit("/products/", 1)[0]
                                    line = f"\n\n*{p.get('name', '')}*"
                                    if p.get("url"):
                                        line += f"\n🛍 Ver: {p['url']}"
                                    if len(variants) > 1:
                                        for v in variants:
                                            v_price_raw = v.get("price", "")
                                            try:
                                                v_price = f"${float(v_price_raw):,.2f}" if v_price_raw else ""
                                            except (ValueError, TypeError):
                                                v_price = v_price_raw
                                            v_id = v.get("id")
                                            cart_url = f"{store_url}/cart/{v_id}:1" if v_id and store_url else None
                                            line += f"\n• *{v.get('title','')}* — {v_price}"
                                            if cart_url:
                                                line += f"\n  🛒 {cart_url}"
                                    else:
                                        variant_id = (variants[0] if variants else {}).get("id")
                                        cart_url = f"{store_url}/cart/{variant_id}:1" if variant_id and store_url else None
                                        if p.get("price_display"):
                                            line += f"\nPrecio: {p['price_display']}"
                                        if cart_url:
                                            line += f"\n🛒 Agregar al carrito: {cart_url}"
                                    extra_lines.append(line)
                                answer += "".join(extra_lines)
                                product_image_url = mentioned[0].get("image") if mentioned else None

                # 4) Agregar link de WhatsApp si el usuario lo solicita explícitamente
                if wa_url and any(k in text_dm for k in ["whats", "whatsapp"]):
                    digits_in = norm_phone(text_in)
                    if digits_in and 8 <= len(digits_in) <= 15:
                        # Usuario compartió su número: redirigir con privacidad
                        answer = (
                            "Gracias por compartir tus datos. Para resguardar tu privacidad, "
                            f"tú inicias la conversación desde aquí 👉 {wa_url}"
                        )
                    else:
                        answer += f"\n\n📱 WhatsApp: {wa_url}"

                add_message(sid, "assistant", answer)
                asyncio.create_task(store_event(tenant_slug, sid, f"{obj}_out", {"to": sender_id, "text": answer[:MAX_TEXT_LENGTH]}))
                asyncio.create_task(log_message(tenant_slug, sid, channel_label, "out", answer, author="bot", page_id=page_id))
                # Enviar respuesta solo si tenemos token (desde DB)
                if not page_token:
                    log.warning(
                        f"[{rid}] DM skip: falta page_token slug={tenant_slug} owner={owner_id} obj={obj}"
                    )
                else:
                    try:
                        log.info(f"[{rid}] Sending message - platform={platform}, participant_id={participant_id}, page_token={(page_token or '')[:20]}...")
                        await meta_send_text_with_refresh(tenant_slug, participant_id, answer, platform=platform, page_token=page_token)
                        log.info(f"[{rid}] Message sent successfully to {participant_id}")
                        # Messenger: carrusel de productos
                        if obj != "instagram" and carousel_elements:
                            try:
                                await meta_send_carousel(page_token, participant_id, carousel_elements)
                                log.info(f"[{rid}] Carousel ({len(carousel_elements)} cards) sent to {participant_id}")
                            except Exception as ce:
                                log.warning(f"[{rid}] meta carousel error: {ce}")
                        # Instagram: imagen del primer producto
                        elif product_image_url:
                            try:
                                await meta_send_image(page_token, participant_id, product_image_url)
                                log.info(f"[{rid}] Product image sent to {participant_id}")
                            except Exception as img_err:
                                log.warning(f"[{rid}] meta image send error: {img_err}")
                    except Exception as e:
                        log.error(f"[{rid}] meta send error to participant={participant_id}, platform={platform}: {e}")

            # Feed / Comments
            for ch in entry.get("changes", []):
                field = ch.get("field")
                value = ch.get("value", {}) or {}

                dedupe_key = _seen_key(
                    obj,
                    owner_id,
                    str(field or ""),
                    str(value.get("verb", "")),
                    str(value.get("comment_id") or value.get("id") or "")
                )
                if meta_event_seen(dedupe_key):
                    log.debug(f"[{rid}] dedupe skip {dedupe_key}")
                    continue

                log.debug(
                    f"[{rid}] change field={field} obj={obj} owner={owner_id} value={json.dumps(value)[:400]}"
                )
                # Facebook Page comments (feed)
                if obj == "page" and field == "feed" and value.get("item") == "comment" and value.get("verb") == "add":
                    comment_id = str(value.get("comment_id", ""))
                    author = value.get("from", {}) or {}
                    author_id = str(author.get("id", ""))
                    author_name = (author.get("name") or "").strip()
                    post_id = str(value.get("post_id") or value.get("parent_id") or "")
                    post_url = f"https://www.facebook.com/{post_id}?comment_id={comment_id}" if post_id else ""
                    text_in = (value.get("message") or "").strip()
                    log.debug(f"[{rid}] feed comment={comment_id} author={author_id} text={text_in!r}")

                    if not comment_id:
                        log.warning(f"[{rid}] feed skip: falta comment_id")
                        continue
                    if not page_token:
                        log.warning(f"[{rid}] feed skip: falta page_token en DB")
                        continue
                    if author_id and page_id and author_id == page_id:
                        log.info(f"[{rid}] feed skip: comentario propio (loop guard)")
                        continue

                    if not bot_active:
                        log.debug(f"[{rid}] bot off, comentario sin respuesta slug={tenant_slug}")
                        continue

                    public_reply = "Gracias por tu comentario. Te escribo por DM para más detalles."
                    if text_in:
                        # Use page-specific settings if available
                        brand_prompt = build_system_for_tenant(t, page_settings=page_settings)
                        reply_messages = [
                            {"role": "system", "content": brand_prompt},
                            {
                                "role": "user",
                                "content": (
                                    "Comentario público: "
                                    + text_in
                                    + "\n\nResponde en 1–2 oraciones, útil y concreta. "
                                      "Evita pedir datos sensibles. Cierra con: 'Te escribo por DM para más detalles.'"
                                ),
                            },
                        ]
                        try:
                            client_reply = client.with_options(timeout=10.0)
                            resp = await tracked_chat_completion(tenant_slug, reply_messages, timeout=10.0)
                            candidate = (resp.choices[0].message.content or "").strip()
                            if candidate:
                                public_reply = candidate
                        except Exception as e:
                            log.warning(f"[{rid}] feed reply LLM fallback: {e}")
                    if "Te escribo por DM para más detalles." not in public_reply:
                        public_reply = public_reply.rstrip() + " Te escribo por DM para más detalles."

                    sid = ensure_session(f"fb:{tenant_slug}:comment:{comment_id}")
                    comment_payload = {
                        "comment_id": comment_id,
                        "author_id": author_id,
                        "author_name": author_name,
                        "post_id": post_id,
                        "post_url": post_url,
                        "participant_id": author_id,
                        "participant_profile": {
                            "id": author_id,
                            "name": author_name or "Comentario de Facebook",
                        },
                        "text": text_in,
                    }
                    await store_event(tenant_slug, sid, "page_comment_in", comment_payload)
                    await log_message(tenant_slug, sid, "facebook_comment", "in", text_in, author=author_name or author_id, payload=comment_payload, page_id=page_id)

                    if META_DRY_RUN:
                        log.debug(f"[{rid}] feed DRY_RUN omitido comment={comment_id}")
                    else:
                        try:
                            await fb_reply_comment(page_token, comment_id, public_reply)
                            await log_message(tenant_slug, sid, "facebook_comment", "out", public_reply, author="bot", payload=comment_payload, page_id=page_id)
                        except Exception as e:
                            log.error(f"[{rid}] fb_reply_comment error: {e}")

                        try:
                            await meta_private_reply_to_comment(page_id, page_token, comment_id,
                                "Hola, seguimos por mensaje para darte soporte rápido. ¿Qué necesitas lograr?")
                        except Exception as e:
                            log.error(f"[{rid}] private reply error: {e}")

                # Instagram comments
                if obj == "instagram" and field == "comments":
                    ig_comment_id = str(value.get("id", "")) or str(value.get("comment_id", ""))
                    author = value.get("from", {}) or {}
                    author_id = str(author.get("id", ""))
                    author_name = (author.get("username") or author.get("name") or "").strip()
                    media = value.get("media", {}) or {}
                    media_id = str(value.get("media_id") or media.get("id") or "")
                    text_in = (value.get("text") or "").strip()
                    log.debug(f"[{rid}] IG comment={ig_comment_id} author={author_id} text={text_in!r}")

                    if not ig_comment_id:
                        log.warning(f"[{rid}] IG skip: falta ig_comment_id")
                        continue
                    if not page_token:
                        log.warning(f"[{rid}] IG skip: falta page_token en DB")
                        continue
                    if author_id and ig_user_id and author_id == ig_user_id:
                        log.info(f"[{rid}] IG skip: comentario propio (loop guard)")
                        continue

                    if not bot_active:
                        log.debug(f"[{rid}] bot off IG comment slug={tenant_slug}")
                        continue

                    public_reply = "Gracias por tu comentario. Te escribo por DM para más detalles."
                    if text_in:
                        # Use page-specific settings if available
                        brand_prompt = build_system_for_tenant(t, page_settings=page_settings)
                        reply_messages = [
                            {"role": "system", "content": brand_prompt},
                            {
                                "role": "user",
                                "content": (
                                    "Comentario público: "
                                    + text_in
                                    + "\n\nResponde en 1–2 oraciones, útil y concreta. "
                                      "Evita pedir datos sensibles. Cierra con: 'Te escribo por DM para más detalles.'"
                                ),
                            },
                        ]
                        try:
                            client_reply = client.with_options(timeout=10.0)
                            resp = await tracked_chat_completion(tenant_slug, reply_messages, timeout=10.0)
                            candidate = (resp.choices[0].message.content or "").strip()
                            if candidate:
                                public_reply = candidate
                        except Exception as e:
                            log.warning(f"[{rid}] IG reply LLM fallback: {e}")
                    if "Te escribo por DM para más detalles." not in public_reply:
                        public_reply = public_reply.rstrip() + " Te escribo por DM para más detalles."

                    sid = ensure_session(f"ig:{tenant_slug}:comment:{ig_comment_id}")
                    comment_payload = {
                        "comment_id": ig_comment_id,
                        "author_id": author_id,
                        "author_name": author_name,
                        "media_id": media_id,
                        "participant_id": author_id,
                        "participant_profile": {
                            "id": author_id,
                            "name": author_name or "Comentario de Instagram",
                            "username": author.get("username"),
                        },
                        "text": text_in,
                    }
                    await store_event(tenant_slug, sid, "instagram_comment_in", comment_payload)
                    await log_message(tenant_slug, sid, "instagram_comment", "in", text_in, author=author_name or author_id, payload=comment_payload, page_id=page_id)

                    if META_DRY_RUN:
                        log.debug(f"[{rid}] IG DRY_RUN omitido comment={ig_comment_id}")
                    else:
                        try:
                            await ig_reply_comment(page_token, ig_comment_id, public_reply)
                            await log_message(tenant_slug, sid, "instagram_comment", "out", public_reply, author="bot", payload=comment_payload, page_id=page_id)
                        except Exception as e:
                            log.error(f"[{rid}] ig_reply_comment error: {e}")

                        try:
                            await meta_private_reply_to_comment(page_id, page_token, ig_comment_id,
                                "Hola, seguimos por mensaje para resolverlo contigo. ¿Puedes contarme un poco más?")
                        except Exception as e:
                            log.error(f"[{rid}] IG private reply error: {e}")

        return {"ok": True}
    except Exception as e:
        log.error(f"[{rid}] webhook error: {e}")
        return {"ok": False}


#rotacion de tokens de meta 
@app.post("/v1/admin/meta/rotate-page-token", dependencies=[Depends(require_admin)])
async def rotate_page_token(tenant: str = Query(...)):
    try:
        res = await refresh_page_token_for_tenant(tenant)
        return {"ok": True, **res}
    except Exception as e:
        raise HTTPException(400, str(e))
    
async def meta_send_carousel(page_token: str, recipient_id: str, elements: list) -> dict:
    """
    Envía un carrusel de productos via Generic Template de Messenger.
    Solo funciona en Facebook Messenger (no en Instagram DMs).
    Cada elemento: title, subtitle, image_url, buttons (max 3).
    """
    if not page_token or not elements:
        return {}
    payload = {
        "recipient": {"id": recipient_id},
        "message": {
            "attachment": {
                "type": "template",
                "payload": {
                    "template_type": "generic",
                    "elements": elements[:10],  # máximo 10 tarjetas
                },
            }
        },
        "messaging_type": "RESPONSE",
    }
    async with httpx.AsyncClient(timeout=10.0) as cx:
        r = await cx.post(
            "https://graph.facebook.com/v20.0/me/messages",
            params=_graph_params(page_token),
            json=payload,
        )
        if r.status_code >= 400:
            log.warning(f"[META][CAROUSEL] error {r.status_code}: {r.text[:200]}")
            return {}
        return r.json()


async def meta_send_image(page_token: str, recipient_id: str, image_url: str) -> dict:
    """Envía una imagen como attachment via Meta Send API (Messenger/Instagram)."""
    if not page_token or not image_url:
        return {}
    payload = {
        "recipient": {"id": recipient_id},
        "message": {
            "attachment": {
                "type": "image",
                "payload": {"url": image_url, "is_reusable": True}
            }
        },
        "messaging_type": "RESPONSE",
    }
    async with httpx.AsyncClient(timeout=10.0) as cx:
        r = await cx.post(
            "https://graph.facebook.com/v20.0/me/messages",
            params=_graph_params(page_token),
            json=payload,
        )
        if r.status_code >= 400:
            log.warning(f"[META][IMG] error {r.status_code}: {r.text[:200]}")
            return {}
        return r.json()


async def meta_send_text_with_refresh(tenant_slug: str, recipient_id: str, text: str, platform: str, page_token: str = None):
    # Si no se proporciona page_token, obtener página activa (multi-tenant)
    if not page_token:
        active_page = await get_active_facebook_page(tenant_slug)
        if active_page:
            page_token = active_page["page_token"]
        else:
            # Fallback: leer desde settings (modelo antiguo)
            t = await fetch_tenant(tenant_slug)
            _, page_token, _ = fb_tokens_from_tenant(t)

    try:
        return await meta_send_text(page_token, recipient_id, text, platform=platform)
    except httpx.HTTPStatusError as e:
        body = e.response.text or ""
        should_refresh = '"code":190' in body and ('"error_subcode":463' in body or "Session has expired" in body)
        if not should_refresh:
            raise
        await refresh_page_token_for_tenant(tenant_slug)
        # reintento - obtener token actualizado
        active_page2 = await get_active_facebook_page(tenant_slug)
        if active_page2:
            page_token2 = active_page2["page_token"]
        else:
            t2 = await fetch_tenant(tenant_slug)
            _, page_token2, _ = fb_tokens_from_tenant(t2)
        return await meta_send_text(page_token2, recipient_id, text, platform=platform)


# ── Streaming SSE con flujo de contacto ────────────────────────────────
@app.post("/v1/chat/stream")
async def chat_stream(input: ChatIn, request: Request, tenant: str = Query(default="")):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    t = await fetch_tenant(tenant)
    if tenant and not t:
        raise HTTPException(404, "Tenant no encontrado")

    key = f"{tenant or 'public'}:{get_client_ip(request)}"
    if is_rate_limited(key):
        raise HTTPException(status_code=429, detail="Too many requests")

    sid = ensure_session(input.sessionId)
    add_message(sid, "user", input.message)
    asyncio.create_task(store_event(tenant or "public", sid, "msg_in", {"text": (input.message or "")[:MAX_TEXT_LENGTH]}))
    asyncio.create_task(log_message(tenant or "public", sid, "web", "in", input.message or "", author="user"))
    catalog_items = await fetch_catalog_for_tenant(t)
    catalog_summary = summarize_catalog_for_prompt(catalog_items)
    system_prompt = build_system_for_tenant(t)
    if catalog_summary:
        system_prompt = f"{system_prompt}\n\n{catalog_summary}"
    messages = build_messages_with_history(sid, system_prompt)

    async def event_generator():
        reservation = None
        try:
            yield sse_event("ok", event="ping")

            text_lc = (input.message or "").lower()
            purchase_intent = any(k in text_lc for k in [
                "compr", "compra", "adquir", "pagar", "pago", "orden", "checkout", "suscrib"
            ])
            flow = get_flow(sid)
            booking_cfg = calendar_cfg_from_tenant(t)
            if flow.get("stage"):
                is_appointment_flow = str(flow.get("stage") or "").startswith("appointment_")
                cancel_appointment = any(k in text_lc for k in ["cancelar", "cancel", "salir", "reiniciar"])
                reset_keys = ["precio", "cost", "cotiza", "catalog", "catalogo", "producto", "plan", "gracias", "otra", "cancel"]
                if (is_appointment_flow and cancel_appointment) or (not is_appointment_flow and (purchase_intent or any(k in text_lc for k in reset_keys) or text_lc.endswith("?"))):
                    log.debug(f"[chat][flow] reset sid={sid}")
                    reset_contact_flow(sid)
                    flow = get_flow(sid)

            if t and not tenant_bot_enabled(t):
                off_msg = ((t.get("settings") or {}).get("bot_off_message") or "El asistente está en pausa. Escríbenos por WhatsApp o envíanos un correo y te respondemos enseguida.")
                add_message(sid, "assistant", off_msg)
                asyncio.create_task(log_message(tenant or "public", sid, "web", "out", off_msg, author="assistant"))
                yield sse_event(json.dumps({"content": off_msg}), event="delta")
                yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                return

            if str(flow.get("stage") or "").startswith("appointment_"):
                appointment_result = await continue_product_appointment(sid, input.message or "", t)
                yield sse_event(json.dumps({"content": appointment_result["content"]}), event="delta")
                if appointment_result.get("checkout_url"):
                    yield sse_event(json.dumps({"checkout_url": appointment_result["checkout_url"], "label": appointment_result.get("label")}), event="ui")
                yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                return

            # ——— Menú interactivo de pruebas e integraciones ———
            _stripped = text_lc.strip()

            if _stripped in {"probar funciones", "probar función", "probar funcion"}:
                _msg = "¿En qué canal quieres probarlo?"
                add_message(sid, "assistant", _msg)
                asyncio.create_task(log_message(tenant or "public", sid, "web", "out", _msg, author="assistant"))
                yield sse_event(json.dumps({"content": _msg}), event="delta")
                yield sse_event(json.dumps({"chips": ["En Meta / Acid IA", "Por WhatsApp", "Aquí en la web"], "whatsapp": None, "showWhatsAppBubble": False}), event="ui")
                yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                return

            if _stripped in {"en meta / acid ia", "en meta/acid ia", "meta / acid ia", "meta/acid ia"}:
                _msg = "En Meta (Facebook e Instagram) el bot puede responder DMs y comentarios con IA.\n\nPuedes simular cualquiera de estos flujos aquí en la web:"
                add_message(sid, "assistant", _msg)
                asyncio.create_task(log_message(tenant or "public", sid, "web", "out", _msg, author="assistant"))
                yield sse_event(json.dumps({"content": _msg}), event="delta")
                yield sse_event(json.dumps({"chips": ["Solicitar cotización", "Agendar una demo", "Ver catálogo"], "whatsapp": None, "showWhatsAppBubble": False}), event="ui")
                yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                return

            if _stripped in {"por whatsapp", "probar por whatsapp"}:
                _wa_num = clean_phone_for_wa((t or {}).get("whatsapp")) if t else None
                _wa_link = f"https://wa.me/{_wa_num}" if _wa_num else None
                _msg = "Por WhatsApp el bot puede:\n\n🗓 Agendar citas con Google Calendar\n🛍 Mostrar catálogo y recibir pedidos\n💳 Generar links de pago (Stripe)\n🔔 Enviar notificaciones proactivas (ej. órdenes Shopify)\n💬 Responder consultas con IA\n\nEscríbenos directamente para probarlo:"
                add_message(sid, "assistant", _msg)
                asyncio.create_task(log_message(tenant or "public", sid, "web", "out", _msg, author="assistant"))
                yield sse_event(json.dumps({"content": _msg}), event="delta")
                yield sse_event(json.dumps({"chips": [], "whatsapp": _wa_link, "showWhatsAppBubble": bool(_wa_link)}), event="ui")
                yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                return

            if _stripped in {"aquí en la web", "aqui en la web", "probar aquí (web)", "probar aqui (web)", "probar aqui"}:
                _msg = "Aquí puedes probar todos los flujos del widget web. Elige uno:"
                add_message(sid, "assistant", _msg)
                asyncio.create_task(log_message(tenant or "public", sid, "web", "out", _msg, author="assistant"))
                yield sse_event(json.dumps({"content": _msg}), event="delta")
                yield sse_event(json.dumps({"chips": ["Solicitar cotización", "Agendar una demo", "Ver catálogo", "Quiero suscribirme"], "whatsapp": None, "showWhatsAppBubble": False}), event="ui")
                yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                return

            if _stripped in {"integraciones", "ver integraciones"}:
                _msg = (
                    "Trabajamos con las siguientes integraciones:\n\n"
                    "🛍 *Shopify* — catálogo de productos, links de compra directa y notificaciones de pedidos por WhatsApp\n"
                    "💳 *Stripe* — pagos únicos y suscripciones recurrentes con checkout seguro\n"
                    "📅 *Google Calendar* — agenda de citas automática con invitaciones por email\n"
                    "📘 *Meta (Facebook & Instagram)* — responde DMs y comentarios con IA\n"
                    "📱 *WhatsApp Business* via Twilio — bot conversacional y notificaciones proactivas\n"
                    "🔗 *API abierta* — conecta cualquier sistema externo via webhooks"
                )
                add_message(sid, "assistant", _msg)
                asyncio.create_task(log_message(tenant or "public", sid, "web", "out", _msg, author="assistant"))
                yield sse_event(json.dumps({"content": _msg}), event="delta")
                _t_settings = (t or {}).get("settings") or {}
                _wchips = _t_settings.get("widget_chips") or ["Solicitar cotización", "Contactar por WhatsApp"]
                yield sse_event(json.dumps({"chips": _wchips, "whatsapp": None, "showWhatsAppBubble": False}), event="ui")
                yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                return

            if _stripped in {"ver catálogo", "ver catalogo", "catálogo", "catalogo"} and catalog_items:
                products = [_format_product_card(p) for p in catalog_items[:8]]
                _msg = "Claro, aquí tienes algunas opciones del catálogo:"
                add_message(sid, "assistant", _msg)
                asyncio.create_task(log_message(tenant or "public", sid, "web", "out", _msg, author="assistant"))
                yield sse_event(json.dumps({"content": _msg}), event="delta")
                yield sse_event(json.dumps({"products": products, "chips": [], "whatsapp": None, "showWhatsAppBubble": False}), event="ui")
                yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                return

            # Atajo: checklist explícito
            if "checklist" in text_lc or text_lc.strip() in {"ver checklist"}:
                checklist = (
                    "Checklist para cotización:\n"
                    "• Objetivo del proyecto (qué problema resolvemos)\n"
                    "• Alcance (módulos/funciones, canales: web/WhatsApp/IG)\n"
                    "• Integraciones (Meta/WhatsApp Business, pasarelas, CRM)\n"
                    "• Volumen estimado (mensajes/mes, usuarios, cargas)\n"
                    "• Datos necesarios (catálogos, FAQs, políticas)\n"
                    "• Tiempos deseados (MVP, go-live)\n"
                    "• Presupuesto/techo y prioridad de features"
                )
                yield sse_event(json.dumps({"content": checklist}), event="delta")
                yield sse_event(json.dumps({}), event="done")
                return

            # ——— PRIORIDAD: intención de compra/suscripción ———
            # 1) Disparo directo por plan (starter/meta) → suscripción
            if purchase_intent and ("starter" in text_lc or "meta" in text_lc):
                plan = "starter" if "starter" in text_lc else "meta"
                try:
                    prices = _tenant_stripe_prices(t)
                    if plan not in prices:
                        prices = await ensure_prices_for_tenant(t)
                    price_id = prices[plan]

                    session = await _create_checkout_for_any(
                        t, price_id=price_id, qty=1, mode="subscription"
                    )
                    yield sse_event(json.dumps({
                        "content": f"Perfecto. Te dejo el enlace para suscribirte al plan {plan.title()}."
                    }), event="delta")
                    yield sse_event(json.dumps({
                        "checkout_url": session["url"],
                        "label": "Pagar suscripción"
                    }), event="ui")
                    yield sse_event(json.dumps({}), event="done")
                    asyncio.create_task(store_event(
                        tenant or "public", sid, "checkout_link_out",
                        {"plan": plan, "url": session["url"]}
                    ))
                    return
                except Exception as e:
                    log.warning(f"checkout por plan falló: {e}")
                    # si falla, continuamos al intento por catálogo

            # 2) Compra por catálogo (pago único)
            if purchase_intent and catalog_items:
                item = _match_catalog_item(text_lc, catalog_items)
                if item:
                    try:
                        if (item.get("appointment") or {}).get("enabled"):
                            appointment_message = await begin_product_appointment(sid, t, item)
                            yield sse_event(json.dumps({"content": appointment_message}), event="delta")
                            yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                            return
                        session = await _create_checkout_for_item(t, item, qty=1, mode="payment")
                        name = (item.get("name") or "este producto")
                        yield sse_event(json.dumps({"content": f"Perfecto. Te dejo el enlace para completar la compra de {name}."}), event="delta")
                        yield sse_event(json.dumps({"checkout_url": session.get("url"), "label": "Comprar ahora"}), event="ui")
                        yield sse_event(json.dumps({}), event="done")
                        asyncio.create_task(store_event(tenant or "public", sid, "checkout_link_out", {"product": item.get("product_id"), "url": session.get("url")}))
                        return
                    except Exception as e:
                        log.warning(f"no se pudo crear checkout por intent: {e}")
                else:
                    # Sin match específico: si solo hay 1, compra directa; si no, ofrecer top 3
                    safe_items = [x for x in catalog_items if (x.get("price_id") or x.get("product_id"))]
                    if len(safe_items) == 1:
                        try:
                            if (safe_items[0].get("appointment") or {}).get("enabled"):
                                appointment_message = await begin_product_appointment(sid, t, safe_items[0])
                                yield sse_event(json.dumps({"content": appointment_message}), event="delta")
                                yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                                return
                            session = await _create_checkout_for_item(t, safe_items[0], qty=1, mode="payment")
                            name = (safe_items[0].get("name") or "este producto")
                            yield sse_event(json.dumps({"content": f"Puedo procesarlo ya. Aquí tienes el enlace para {name}."}), event="delta")
                            yield sse_event(json.dumps({"checkout_url": session.get("url"), "label": "Comprar ahora"}), event="ui")
                            yield sse_event(json.dumps({}), event="done")
                            asyncio.create_task(store_event(tenant or "public", sid, "checkout_link_out", {"product": safe_items[0].get("product_id"), "url": session.get("url")}))
                            return
                        except Exception as e:
                            log.warning(f"checkout directo (1 item) falló: {e}")
                    appointment_choices = [item for item in safe_items if (item.get("appointment") or {}).get("enabled")]
                    if len(appointment_choices) > 1 and len(appointment_choices) == len(safe_items):
                        flow["stage"] = "appointment_choose_product"
                        flow["appointment_products"] = appointment_choices
                        lines = ["¿Qué tipo de cita quieres agendar?"]
                        lines.extend(f"{index}. {item.get('name')} — {(item.get('appointment') or {}).get('type') or 'Cita'}" for index, item in enumerate(appointment_choices[:8], 1))
                        yield sse_event(json.dumps({"content": "\n".join(lines)}), event="delta")
                        yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                        return
                    # Mostrar chips de selección
                    names = [x.get("name") for x in safe_items[:3] if x.get("name")]
                    if names:
                        yield sse_event(json.dumps({"content": "¿Cuál quieres comprar?"}), event="delta")
                        yield sse_event(json.dumps({"chips": names}), event="ui")
                        yield sse_event(json.dumps({}), event="done")
                        return

            # ——— SOLO si no hubo compra, corren los flows de contacto/cotización ———
            if flow["stage"] is None and wants_booking(input.message):
                appointment_items = [item for item in catalog_items if (item.get("appointment") or {}).get("enabled")]
                matched_appointment = _match_catalog_item(text_lc, appointment_items) if appointment_items else None
                if not matched_appointment and len(appointment_items) == 1:
                    matched_appointment = appointment_items[0]
                if matched_appointment:
                    appointment_message = await begin_product_appointment(sid, t, matched_appointment)
                    yield sse_event(json.dumps({"content": appointment_message}), event="delta")
                    yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                    return
                if len(appointment_items) > 1:
                    flow["stage"] = "appointment_choose_product"
                    flow["appointment_products"] = appointment_items
                    lines = ["¿Qué tipo de cita quieres agendar?"]
                    lines.extend(f"{index}. {item.get('name')} — {(item.get('appointment') or {}).get('type') or 'Cita'}" for index, item in enumerate(appointment_items[:8], 1))
                    yield sse_event(json.dumps({"content": "\n".join(lines)}), event="delta")
                    yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                    return
                if not google_calendar_ready_for_tenant(t):
                    msg = "Podemos agendarte, pero Google Calendar aún no está configurado. Si quieres, te tomo tus datos por WhatsApp o correo."
                    yield sse_event(json.dumps({"content": msg}), event="delta")
                    yield sse_event(json.dumps({"chips": ["WhatsApp", "Email"]}), event="ui")
                    yield sse_event(json.dumps({}), event="done")
                    return
                flow["stage"] = "booking_collect"
                flow["booking_fields"] = booking_cfg["collect_fields"]
                flow["booking_answers"] = {}
                flow["booking_index"] = 0
                first_field = flow["booking_fields"][0]
                yield sse_event(json.dumps({"content": "Perfecto, vamos a agendar tu cita."}), event="delta")
                yield sse_event(json.dumps({"content": booking_question_for_field(first_field)}), event="delta")
                yield sse_event(json.dumps({}), event="done")
                return

            if flow["stage"] == "booking_collect":
                fields = flow.get("booking_fields") or booking_cfg["collect_fields"]
                idx = int(flow.get("booking_index") or 0)
                if idx < 0 or idx >= len(fields):
                    idx = 0
                current_field = fields[idx]
                ok, normalized, error_msg = validate_booking_field_value(current_field, input.message or "")
                if not ok:
                    yield sse_event(json.dumps({"content": error_msg}), event="delta")
                    yield sse_event(json.dumps({"content": booking_question_for_field(current_field)}), event="delta")
                    yield sse_event(json.dumps({}), event="done")
                    return

                answers = flow.setdefault("booking_answers", {})
                answers[current_field] = normalized

                if current_field == "name" and not flow.get("name"):
                    flow["name"] = normalized.title()
                if current_field in {"email", "whatsapp", "phone"} and not flow.get("method"):
                    flow["method"] = "email" if current_field == "email" else "whatsapp"
                    flow["contact"] = normalized

                next_idx = idx + 1
                flow["booking_index"] = next_idx
                if next_idx < len(fields):
                    next_field = fields[next_idx]
                    yield sse_event(json.dumps({"content": booking_question_for_field(next_field)}), event="delta")
                    yield sse_event(json.dumps({}), event="done")
                    return

                try:
                    event_data = await create_google_calendar_event(t, sid, answers)
                    lead_contact = answers.get("email") or answers.get("whatsapp") or answers.get("phone") or "n/a"
                    lead_method = "email" if answers.get("email") else "whatsapp" if answers.get("whatsapp") else "llamada"
                    lead_name = answers.get("name") or "Prospecto"
                    lead = await save_lead(
                        tenant or "public",
                        sid,
                        lead_name,
                        lead_method,
                        str(lead_contact),
                        meta={
                            "source": "widget",
                            "booking": answers,
                            "calendar_event_id": event_data.get("id"),
                        },
                    )
                    if db_engine:
                        try:
                            async with db_engine.begin() as conn:
                                await conn.execute(
                                    text("""INSERT INTO events (tenant_slug, session_id, type, payload)
                                            VALUES (:tenant, :sid, 'booking_created', CAST(:payload AS JSONB))"""),
                                    {
                                        "tenant": tenant or "public",
                                        "sid": sid,
                                        "payload": json.dumps({
                                            "calendar_event_id": event_data.get("id"),
                                            "calendar_link": event_data.get("html_link"),
                                            "lead_id": lead.get("id"),
                                        }),
                                    },
                                )
                        except Exception as e:
                            log.warning(f"event booking_created not stored: {e}")

                    confirm_date = answers.get("date")
                    confirm_time = answers.get("time")
                    confirmation = f"✅ Listo, tu cita quedó agendada para el {confirm_date} a las {confirm_time}."
                    yield sse_event(json.dumps({"content": confirmation}), event="delta")
                    yield sse_event(json.dumps({
                        "booking": {
                            "status": "created",
                            "event_id": event_data.get("id"),
                            "event_link": event_data.get("html_link"),
                            "meet_link": event_data.get("hangout_link"),
                        }
                    }), event="ui")
                    yield sse_event(json.dumps({}), event="done")
                    reset_contact_flow(sid)
                    return
                except Exception as e:
                    log.warning(f"no se pudo crear cita en Google Calendar: {e}")
                    fallback = (
                        "No pude crear la cita automáticamente en Google Calendar en este momento. "
                        "Ya tengo tus datos; te contactamos para confirmar el horario."
                    )
                    yield sse_event(json.dumps({"content": fallback}), event="delta")
                    yield sse_event(json.dumps({}), event="done")
                    reset_contact_flow(sid)
                    return

            if flow["stage"] is None and wants_quote(input.message):
                flow.update({"stage": "ask_name"})
                yield sse_event(json.dumps({"content": "Genial, te ayudo con la cotización. ¿Cuál es tu nombre completo?"}), event="delta")
                yield sse_event(json.dumps({}), event="done")
                return

            if flow["stage"] == "ask_name":
                name = (input.message or "").strip()
                if not name:
                    yield sse_event(json.dumps({"content": "¿Me compartes tu nombre, por favor?"}), event="delta")
                    yield sse_event(json.dumps({}), event="done")
                    return
                flow["name"] = name.title()
                flow["stage"] = "ask_method"
                yield sse_event(json.dumps({"content": f"Gracias, {flow['name']}. ¿Cómo prefieres que te contactemos?"}), event="delta")
                yield sse_event(json.dumps({"chips": ["WhatsApp","Email","Llamada"]}), event="ui")
                yield sse_event(json.dumps({}), event="done")
                return

            if flow["stage"] == "ask_method":
                m = (input.message or "").strip().lower()
                if "whats" in m:
                    m = "whatsapp"
                if m not in {"whatsapp","email","llamada"}:
                    yield sse_event(json.dumps({"content":"Elige una opción: WhatsApp, Email o Llamada."}), event="delta")
                    yield sse_event(json.dumps({"chips": ["WhatsApp","Email","Llamada"]}), event="ui")
                    yield sse_event(json.dumps({}), event="done")
                    return
                flow["method"] = m
                flow["stage"] = "ask_value"
                q = "Perfecto. ¿Cuál es tu número con lada?" if m=="llamada" else \
                    "Perfecto. ¿Cuál es tu WhatsApp (con lada)?" if m=="whatsapp" else \
                    "Perfecto. ¿Cuál es tu correo electrónico?"
                yield sse_event(json.dumps({"content": q}), event="delta")
                yield sse_event(json.dumps({}), event="done")
                return

            if flow["stage"] == "ask_value":
                value = (input.message or "").strip()
                ok = (is_phone(value) if flow["method"] in {"whatsapp","llamada"} else is_email(value))
                if not ok:
                    msg_bad = "Parece que no es un teléfono válido. Intenta con lada." if flow["method"] in {"whatsapp","llamada"} \
                              else "Mmh, ese correo no se ve válido. ¿Lo revisas?"
                    yield sse_event(json.dumps({"content": msg_bad}), event="delta")
                    yield sse_event(json.dumps({}), event="done")
                    return

                contact = norm_phone(value) if flow["method"] in {"whatsapp","llamada"} else value.strip().lower()
                lead = await save_lead(tenant or "public", sid, flow["name"], flow["method"], contact, meta={"source":"widget"})

                try:
                    if db_engine:
                        async with db_engine.begin() as conn:
                            await conn.execute(
                                text("""INSERT INTO events (tenant_slug, session_id, type, payload)
                                        VALUES (:tenant, :sid, 'lead_saved', CAST(:payload AS JSONB))"""),
                                {"tenant": tenant or "public", "sid": sid, "payload": json.dumps({"lead_id": lead.get("id")})}
                            )
                except Exception as e:
                    log.warning(f"event lead_saved not stored: {e}")

                base = f"Listo, registré tus datos: {flow['name']} · {flow['method']}."
                if flow["method"] == "whatsapp":
                    wa_url = tenant_whatsapp_url(t, prefill=f"Hola, soy {flow['name']} y vengo del asistente")
                    msg_text = base + (f" Puedes escribirnos por WhatsApp aquí: 👉 {wa_url}" if wa_url else " Puedes escribirnos por WhatsApp en el botón de abajo.")
                    yield sse_event(json.dumps({"content": msg_text}), event="delta")
                    if wa_url:
                        yield sse_event(json.dumps({"whatsapp": wa_url, "whatsappLabel": "Abrir WhatsApp"}), event="ui")
                    yield sse_event(json.dumps({"lead":{"id": lead.get("id"), "status":"saved"}}), event="ui")
                    yield sse_event(json.dumps({}), event="done")
                    reset_contact_flow(sid)
                    return

                elif flow["method"] == "email":
                    yield sse_event(json.dumps({"content": base + " Puedo compartir aquí un checklist breve para definir el alcance. ¿Quieres verlo?"}), event="delta")
                    yield sse_event(json.dumps({"chips": ["Ver checklist"]}), event="ui")
                    yield sse_event(json.dumps({"lead":{"id": lead.get("id"), "status":"saved"}}), event="ui")
                    yield sse_event(json.dumps({}), event="done")
                    reset_contact_flow(sid)
                    return

                else:
                    yield sse_event(json.dumps({"content": base + " Para agendar, comparte 2–3 opciones con día y hora (ej.: mié 10:00–10:30; jue 16:00–16:30)."}), event="delta")
                    try:
                        SESSIONS[sid]["last_lead_id"] = lead.get("id")
                    except Exception:
                        pass
                    flow["stage"] = "ask_slot"
                    yield sse_event(json.dumps({"lead":{"id": lead.get("id"), "status":"saved"}}), event="ui")
                    yield sse_event(json.dumps({}), event="done")
                    return

            if flow["stage"] == "ask_slot":
                slot_text = (input.message or "").strip()
                if len(slot_text) < 5 or slot_text.lower() in {"cualquier hora","a cualquier hora","cuando sea","si","sí"}:
                    yield sse_event(json.dumps({"content":"¿Puedes darme 2–3 opciones concretas con día y hora? (ej.: mié 10:00–10:30; jue 16:00–16:30)"}), event="delta")
                    yield sse_event(json.dumps({}), event="done")
                    return
                try:
                    lead_id = SESSIONS[sid].get("last_lead_id")
                    if db_engine and lead_id:
                        async with db_engine.begin() as conn:
                            await conn.execute(
                                text("UPDATE leads SET meta = COALESCE(meta,'{}'::jsonb) || CAST(:add AS JSONB) WHERE id = :id"),
                                {"add": json.dumps({"preferred_slot": slot_text}), "id": lead_id}
                            )
                        async with db_engine.begin() as conn:
                            await conn.execute(
                                text("""INSERT INTO events (tenant_slug, session_id, type, payload)
                                        VALUES (:tenant, :sid, 'lead_slot', CAST(:payload AS JSONB))"""),
                                {"tenant": tenant or "public", "sid": sid, "payload": json.dumps({"lead_id": lead_id, "slot": slot_text})}
                            )
                except Exception as e:
                    log.warning(f"no se pudo guardar preferred_slot: {e}")
                yield sse_event(json.dumps({"content": f"Perfecto, anoté: {slot_text}. Cuando gustes podemos confirmar por aquí o por WhatsApp."}), event="delta")
                yield sse_event(json.dumps({}), event="done")
                reset_contact_flow(sid)
                return

            # ——— Respuesta del LLM si no hubo ninguna de las rutas anteriores ———
            if USE_MOCK:
                full = f"(mock) Recibí: {input.message}"
                for ch in full:
                    yield sse_event(json.dumps({"content": ch}), event="delta")
                    await asyncio.sleep(0)
                add_message(sid, "assistant", full)
                asyncio.create_task(log_message(tenant or "public", sid, "web", "out", full, author="assistant"))
                ui = suggest_ui_for_text(input.message, t)
                yield sse_event(json.dumps(ui), event="ui")
                yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")
                return

            final_text = ""
            reservation = await ensure_token_budget(tenant, messages)
            estimated_input_tokens = reservation["estimated_input"]
            output_limit = reservation["max_output_tokens"]
            client_rt = client.with_options(timeout=60.0)
            stream = None
            for attempt in range(2):
                try:
                    stream = client_rt.chat.completions.create(
                        model=OPENAI_MODEL,
                        messages=messages,
                        max_tokens=output_limit,
                        stream=True,
                        stream_options={"include_usage": True},
                    )
                    break
                except Exception as e:
                    if attempt == 1:
                        raise
                    await asyncio.sleep(0.7)

            if stream is None:
                raise RuntimeError("No se pudo iniciar stream")

            stream_usage = None
            for chunk in stream:
                if getattr(chunk, "usage", None):
                    stream_usage = chunk.usage
                choices = getattr(chunk, "choices", None) or []
                piece = getattr(choices[0].delta, "content", None) if choices else None
                if piece:
                    final_text += piece
                    yield sse_event(json.dumps({"content": piece}), event="delta")
                    await asyncio.sleep(0)
                if await request.is_disconnected():
                    if stream_usage:
                        await settle_token_budget(tenant, reservation, int(stream_usage.prompt_tokens or 0), int(stream_usage.completion_tokens or 0))
                    else:
                        await settle_token_budget(tenant, reservation, estimated_input_tokens, rough_token_count(final_text))
                    reservation = None
                    add_message(sid, "assistant", final_text)
                    asyncio.create_task(log_message(tenant or "public", sid, "web", "out", final_text, author="assistant"))
                    return

            if stream_usage:
                await record_token_usage(tenant, int(stream_usage.prompt_tokens or 0), int(stream_usage.completion_tokens or 0))
            else:
                await record_token_usage(tenant, estimated_input_tokens, rough_token_count(final_text))
            reservation = None
            add_message(sid, "assistant", final_text)
            asyncio.create_task(store_event(tenant or "public", sid, "msg_out", {"text": final_text[:MAX_TEXT_LENGTH]}))
            asyncio.create_task(log_message(tenant or "public", sid, "web", "out", final_text, author="assistant"))
            ui = suggest_ui_for_text(input.message, t)

            # Tarjetas de productos: mostrar si el bot mencionó algún producto del catálogo
            if catalog_items:
                combined_query = f"{input.message} {final_text}"
                top_products = _find_top_products(combined_query, catalog_items, top_n=3)
                # Mostrar tarjetas si algún producto del top aparece mencionado en la respuesta
                final_lc = final_text.lower()
                mentioned = [p for p in top_products if (p.get("name") or "").lower() in final_lc]
                if not mentioned:
                    # Fallback: mostrar si hay intención explícita del usuario
                    rec_keywords = [
                        "recomiend", "qué tienes", "que tienes", "tienes", "busco", "necesito",
                        "qué producto", "que producto", "opciones", "sugier",
                        "catálogo", "catalogo", "para mí", "para mi",
                        "cuál sería", "cual seria", "mostrar", "ver product",
                        "hay ", "tienen", "venden", "disponib",
                    ]
                    if any(k in text_lc for k in rec_keywords):
                        mentioned = top_products
                if mentioned:
                    ui["products"] = [_format_product_card(p) for p in mentioned]

            yield sse_event(json.dumps(ui), event="ui")
            yield sse_event(json.dumps({"done": True, "sessionId": sid}), event="done")

        except Exception as e:
            if reservation is not None:
                try:
                    await settle_token_budget(tenant, reservation, 0, 0)
                except Exception as release_error:
                    log.error(f"SSE token reservation release failed: {release_error}")
            log.error(f"SSE ERROR: {e}")
            yield sse_event(json.dumps({"error": str(e)}), event="error")

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control":"no-cache","Connection":"keep-alive","X-Accel-Buffering":"no"}
    )


# ── Auth endpoints ─────────────────────────────────────────────────────
@app.post("/auth/login", response_model=AuthTokenOut)
async def auth_login(body: LoginIn):
    user = await fetch_user_by_email(body.email)
    if not user or not verify_password(body.password, user.get("password_hash", "")):
        raise HTTPException(status_code=401, detail="Credenciales inválidas")
    token = create_access_token(user["id"], user["tenant_slug"])
    if db_engine:
        try:
            async with db_engine.begin() as conn:
                await conn.execute(
                    text("UPDATE users SET updated_at = NOW() WHERE id = :id"),
                    {"id": user["id"]}
                )
        except Exception as e:
            log.debug(f"auth login update failed: {e}")
    return AuthTokenOut(access_token=token, must_change_password=bool(user.get("must_change_password")))


@app.post("/auth/change-password")
async def auth_change_temporary_password(body: ChangeTemporaryPasswordIn, current = Depends(require_user)):
    if not db_engine:
        raise HTTPException(503, "Database not configured")
    if not verify_password(body.current_password, current.get("password_hash", "")):
        raise HTTPException(400, "La contraseña temporal actual no es correcta.")
    if body.current_password == body.new_password:
        raise HTTPException(400, "La nueva contraseña debe ser diferente.")
    async with db_engine.begin() as conn:
        await conn.execute(text("""
            UPDATE users SET password_hash = :password_hash,
                must_change_password = FALSE, updated_at = NOW()
            WHERE id = :id
        """), {"password_hash": hash_password(body.new_password), "id": current["id"]})
    return {"ok": True, "message": "Contraseña actualizada. Ya puedes entrar a Acid Dash."}


@app.post("/auth/forgot-password")
async def auth_forgot_password(body: ForgotPasswordIn, request: Request):
    generic_msg = "Si el correo existe, te enviamos un enlace para recuperar tu contraseña."
    user = await fetch_user_by_email(body.email)
    if not user:
        return {"ok": True, "message": generic_msg}

    try:
        reset_token = await create_password_reset_token(user, requested_ip=get_client_ip(request))
        if not reset_token:
            return {"ok": True, "message": generic_msg}

        reset_link = f"{FRONTEND_BASE_URL}/reset-password?token={quote_plus(reset_token)}"
        ttl = max(5, PASSWORD_RESET_TOKEN_TTL_MINUTES)
        email_body = f"""
        <h2>Recuperación de contraseña</h2>
        <p>Recibimos una solicitud para restablecer tu contraseña.</p>
        <p>Haz clic en este enlace para continuar:</p>
        <p><a href="{reset_link}">{reset_link}</a></p>
        <p>Este enlace expira en {ttl} minutos.</p>
        <p>Si tú no solicitaste este cambio, puedes ignorar este correo.</p>
        """
        await send_email_notification(
            to_email=(user.get("email") or body.email).strip().lower(),
            subject="Recupera tu contraseña - Acid IA",
            body=email_body
        )
    except Exception as e:
        log.error(f"forgot-password error for {body.email}: {e}")

    return {"ok": True, "message": generic_msg}


@app.post("/auth/reset-password")
async def auth_reset_password(body: ResetPasswordIn):
    if not db_engine:
        raise HTTPException(503, "Database not configured")
    raw_token = (body.token or "").strip()
    if not raw_token:
        raise HTTPException(400, "Token inválido")

    token_hash = hash_password_reset_token(raw_token)
    async with db_engine.begin() as conn:
        row = (await conn.execute(
            text("""
                UPDATE password_reset_tokens
                SET used_at = NOW()
                WHERE token_hash = :token_hash
                  AND used_at IS NULL
                  AND expires_at > NOW()
                RETURNING user_id, email
            """),
            {"token_hash": token_hash}
        )).first()

        if not row:
            raise HTTPException(400, "Token inválido o expirado")

        user_id = int(row.user_id)
        new_password_hash = hash_password(body.new_password)
        await conn.execute(
            text("""
                UPDATE users
                SET password_hash = :password_hash,
                    must_change_password = FALSE,
                    updated_at = NOW()
                WHERE id = :id
            """),
            {"password_hash": new_password_hash, "id": user_id}
        )

    return {"ok": True, "message": "Contraseña actualizada correctamente."}


@app.get("/auth/me")
async def auth_me(current = Depends(require_user)):
    tenant = await fetch_tenant(current["tenant_slug"])
    acidia_admin = is_acidia_admin(current)
    return {
        "is_acidia_admin": acidia_admin,
        "user": {
            "id": current["id"],
            "email": current["email"],
            "tenant": current["tenant_slug"],
            "role": current.get("role"),
        },
        "tenant": sanitize_public_data(tenant),
        "plan": (tenant or {}).get("settings", {}).get("plan_key", "starter_web"),
        "plan_origin": (tenant or {}).get("settings", {}).get("signup_source"),
        "onboarding_complete": acidia_admin or (tenant or {}).get("settings", {}).get("onboarding_complete", True),
        "onboarding_step": (tenant or {}).get("settings", {}).get("onboarding_step", 0),
        "onboarding": (tenant or {}).get("settings", {}).get("onboarding", {}),
    }


@app.post("/auth/onboarding")
async def save_onboarding(body: OnboardingUpdateIn, current=Depends(require_user)):
    if not db_engine:
        raise HTTPException(503, "Database not configured")
    tenant = await fetch_tenant(current["tenant_slug"])
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    settings = (tenant.get("settings") or {}).copy()
    onboarding = (settings.get("onboarding") or {}).copy()
    onboarding.pop("whatsapp_business_phone", None)
    updates = body.model_dump(exclude_unset=True)
    completed = bool(updates.pop("completed", False))
    step = updates.pop("step", None)
    website_type = updates.get("website_type")
    if updates.get("contact_email") and not is_email(str(updates["contact_email"])):
        raise HTTPException(400, "El correo de contacto no es válido.")
    if website_type and website_type not in {"existing", "build_with_acidia", "later"}:
        raise HTTPException(400, "Opción de sitio web inválida.")
    if step is not None:
        settings["onboarding_step"] = step
    for key, value in updates.items():
        if value is not None:
            onboarding[key] = value.strip() if isinstance(value, str) else value
    settings["onboarding"] = onboarding
    if onboarding.get("business_name"):
        settings["brand_name"] = onboarding["business_name"]
    if onboarding.get("assistant_tone"):
        settings["tone"] = onboarding["assistant_tone"]
    if onboarding.get("contact_email"):
        settings["contact_email"] = onboarding["contact_email"]
    if onboarding.get("contact_phone"):
        settings["contact_phone"] = onboarding["contact_phone"]
    if onboarding.get("notification_phone"):
        settings["orders_notify_phone"] = onboarding["notification_phone"]
    if website_type == "existing" and onboarding.get("website_url"):
        settings["website"] = onboarding["website_url"]
    if completed:
        settings["onboarding_complete"] = True
        settings["onboarding_completed_at"] = datetime.now(timezone.utc).isoformat()
    notify_website_request = website_type == "build_with_acidia" and completed and not onboarding.get("website_request_notified")
    if notify_website_request:
        onboarding["website_request_notified"] = True
        settings["onboarding"] = onboarding
    async with db_engine.begin() as conn:
        await conn.execute(text("""
            UPDATE tenants
            SET name = COALESCE(:name, name), settings = CAST(:settings AS JSONB), updated_at = NOW()
            WHERE slug = :slug
        """), {
            "name": onboarding.get("business_name"),
            "settings": json.dumps(settings),
            "slug": current["tenant_slug"],
        })
        if notify_website_request:
            await conn.execute(text("""
                INSERT INTO events (tenant_slug, session_id, type, payload)
                VALUES (:tenant, :sid, 'website_build_request', CAST(:payload AS JSONB))
            """), {
                "tenant": current["tenant_slug"],
                "sid": f"onboarding:{current['tenant_slug']}",
                "payload": json.dumps({
                    "business_name": onboarding.get("business_name") or tenant.get("name"),
                    "contact_email": onboarding.get("contact_email") or current.get("email"),
                    "contact_phone": onboarding.get("contact_phone"),
                    "website_url": onboarding.get("website_url"),
                }),
            })
    if notify_website_request:
        await send_email_notification(
            to_email=ADMIN_EMAIL,
            subject=f"Solicitud de sitio web AcidIA: {tenant.get('name')}",
            body=f"El cliente {tenant.get('name')} ({current.get('email')}) solicitó que AcidIA desarrolle su sitio web.\nURL actual: {onboarding.get('website_url') or 'No proporcionada'}",
        )
        await send_email_notification(
            to_email=(onboarding.get("contact_email") or current.get("email") or "").strip(),
            subject="Recibimos tu solicitud de sitio web - AcidIA",
            body=f"Hola, recibimos tu solicitud para desarrollar el sitio web de {onboarding.get('business_name') or tenant.get('name')}. El equipo de AcidIA se pondrá en contacto contigo para coordinar los siguientes pasos.",
        )
    if completed:
        customer_email = str(current.get("email") or "").strip()
        business_name = html_escape(str(onboarding.get("business_name") or tenant.get("name") or "tu negocio"))
        customer_email_html = html_escape(customer_email)
        plan = get_plan_definition(settings.get("plan_key"))
        plan_name = html_escape(str(plan.get("name") if plan else settings.get("plan_key") or "Starter Web"))
        completion_status_changed = False

        if customer_email and not settings.get("onboarding_welcome_email_sent"):
            welcome_sent = await send_email_notification(
                to_email=customer_email,
                subject="¡Bienvenido a AcidIA! Tu espacio ya está listo",
                body=(
                    f"<h1>¡Bienvenido a AcidIA, {business_name}!</h1>"
                    "<p>Terminaste la configuración inicial y tu espacio ya está listo para usar.</p>"
                    f"<p>Entra a <a href=\"{html_escape(SITE_URL.rstrip('/'))}/dashboard\">Acid Dash</a> para continuar configurando tu asistente e integraciones.</p>"
                    "<p>Gracias por confiar en AcidIA.</p>"
                ),
            )
            if welcome_sent:
                settings["onboarding_welcome_email_sent"] = True
                completion_status_changed = True

        if ADMIN_EMAIL and not settings.get("onboarding_admin_completion_email_sent"):
            admin_sent = await send_email_notification(
                to_email=ADMIN_EMAIL,
                subject=f"Setup completado: {business_name}",
                body=(
                    "<h1>Un cliente terminó el onboarding</h1>"
                    f"<p><strong>Negocio:</strong> {business_name}</p>"
                    f"<p><strong>Tenant:</strong> {html_escape(str(current['tenant_slug']))}</p>"
                    f"<p><strong>Cuenta:</strong> {customer_email_html}</p>"
                    f"<p><strong>Paquete:</strong> {plan_name}</p>"
                    f"<p><strong>Finalizado:</strong> {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}</p>"
                ),
            )
            if admin_sent:
                settings["onboarding_admin_completion_email_sent"] = True
                completion_status_changed = True

        if completion_status_changed:
            async with db_engine.begin() as conn:
                await conn.execute(
                    text("UPDATE tenants SET settings = CAST(:settings AS JSONB), updated_at = NOW() WHERE slug = :slug"),
                    {"settings": json.dumps(settings), "slug": current["tenant_slug"]},
                )
    return {
        "ok": True,
        "onboarding_complete": bool(settings.get("onboarding_complete", False)),
        "onboarding_step": settings.get("onboarding_step", 0),
        "onboarding": onboarding,
    }


@app.get("/auth/tenants")
async def get_user_tenants(current = Depends(require_user)):
    """Obtiene todas las marcas/tenants que puede gestionar el usuario."""
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    user_id = current["id"]

    async with db_engine.connect() as conn:
        # Obtener todos los tenants del usuario
        result = await conn.execute(
            text("""
                SELECT slug, name, whatsapp, settings, stripe_acct, web_domains
                FROM tenants
                WHERE owner_user_id = :user_id
                ORDER BY name
            """),
            {"user_id": user_id}
        )

        tenants = []
        for row in result.mappings():
            tenant_data = dict(row)

            # Verificar si tiene Facebook/Instagram conectado
            fb_result = await conn.execute(
                text("SELECT COUNT(*) FROM facebook_pages WHERE tenant_slug = :slug"),
                {"slug": tenant_data["slug"]}
            )
            fb_count = fb_result.scalar()

            # Verificar si tiene Twilio WhatsApp configurado
            settings = tenant_data.get("settings") or {}
            has_twilio = bool(
                settings.get("twilio_account_sid") and
                settings.get("twilio_auth_token") and
                settings.get("twilio_whatsapp_from")
            )
            has_google_calendar = bool(
                settings.get("google_calendar_enabled")
                and settings.get("google_calendar_id")
                and (settings.get("google_refresh_token") or _load_google_service_account_info())
            )

            tenant_data["has_facebook"] = fb_count > 0
            tenant_data["stripe_acct"] = tenant_data.get("stripe_acct") or settings.get("stripe_acct")
            tenant_data["settings"] = sanitize_public_data(settings)
            tenant_data["integrations"] = {
                "facebook": fb_count > 0,
                "stripe": bool(tenant_data.get("stripe_acct")),
                "catalog": bool(tenant_data.get("stripe_acct") or (settings.get("shopify_domain") and (settings.get("shopify_admin_token") or settings.get("shopify_storefront_token")))),
                "web": len(tenant_data.get("web_domains", [])) > 0 if tenant_data.get("web_domains") else False,
                "whatsapp": has_twilio or bool(tenant_data.get("whatsapp")),
                "google_calendar": has_google_calendar,
            }

            tenants.append(tenant_data)

    return {"tenants": tenants}


# ── Google OAuth endpoints ─────────────────────────────────────────────
@app.options("/auth/google/connect")
async def options_google_connect():
    return Response(status_code=204)

@app.get("/auth/google/connect")
async def google_oauth_connect(current = Depends(require_user)):
    if not google_oauth_configured():
        raise HTTPException(500, "GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET o GOOGLE_REDIRECT_URI no configurados")
    if not AUTH_SECRET:
        raise HTTPException(500, "AUTH_SECRET no configurado")

    state = jwt.encode(
        {
            "tenant_slug": current["tenant_slug"],
            "user_id": current["id"],
            "exp": datetime.now(timezone.utc) + timedelta(minutes=10)
        },
        AUTH_SECRET,
        algorithm="HS256"
    )
    scope = quote_plus(" ".join(GOOGLE_OAUTH_SCOPES))
    auth_url = (
        "https://accounts.google.com/o/oauth2/v2/auth"
        f"?client_id={quote_plus(GOOGLE_CLIENT_ID)}"
        f"&redirect_uri={quote_plus(GOOGLE_REDIRECT_URI)}"
        "&response_type=code"
        f"&scope={scope}"
        "&access_type=offline"
        "&include_granted_scopes=true"
        "&prompt=consent"
        f"&state={quote_plus(state)}"
    )
    return {"auth_url": auth_url}

@app.get("/auth/google/callback")
async def google_oauth_callback(
    code: Optional[str] = Query(None),
    state: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
    error_description: Optional[str] = Query(None),
):
    frontend_url = FRONTEND_BASE_URL or "http://localhost:5173"
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    if error:
        msg = quote_plus(error_description or error)
        return Response(
            status_code=302,
            headers={"Location": f"{frontend_url}/dashboard?google_error={msg}"}
        )

    if not code or not state:
        raise HTTPException(400, "Parámetros incompletos en callback de Google")

    try:
        state_data = jwt.decode(state, AUTH_SECRET, algorithms=["HS256"])
        tenant_slug = state_data["tenant_slug"]
    except Exception:
        raise HTTPException(400, "Estado OAuth inválido o expirado")

    tenant = await fetch_tenant(tenant_slug)
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    if not google_oauth_configured():
        raise HTTPException(500, "Google OAuth no está configurado en el backend")

    async with httpx.AsyncClient(timeout=20) as hc:
        resp = await hc.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "redirect_uri": GOOGLE_REDIRECT_URI,
                "grant_type": "authorization_code",
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

    if resp.status_code >= 400:
        log.error(f"Google token exchange failed for tenant {tenant_slug}: {resp.text}")
        return Response(
            status_code=302,
            headers={"Location": f"{frontend_url}/dashboard?google_error={quote_plus('No se pudo conectar Google Calendar')}"}
        )

    payload = resp.json()
    access_token = (payload.get("access_token") or "").strip()
    refresh_token = (payload.get("refresh_token") or "").strip()
    expires_in = int(payload.get("expires_in") or 3600)

    if not access_token:
        return Response(
            status_code=302,
            headers={"Location": f"{frontend_url}/dashboard?google_error={quote_plus('Google no devolvió access token')}"}
        )

    email = ""
    try:
        email = await fetch_google_user_email(access_token)
    except Exception as e:
        log.warning(f"No se pudo obtener email de Google para tenant {tenant_slug}: {e}")

    settings = (tenant.get("settings") or {}).copy()
    existing_refresh_token = (settings.get("google_refresh_token") or "").strip()
    settings.update({
        "google_access_token": access_token,
        "google_refresh_token": refresh_token or existing_refresh_token,
        "google_token_expiry": _google_token_expiry_iso(expires_in),
        "google_account_email": email,
        "google_calendar_auth_mode": "oauth",
    })

    async with db_engine.begin() as conn:
        await conn.execute(
            text("UPDATE tenants SET settings = :settings, updated_at = NOW() WHERE slug = :slug"),
            {"settings": json.dumps(settings), "slug": tenant_slug}
        )

    return Response(
        status_code=302,
        headers={"Location": f"{frontend_url}/dashboard?google_connected=true"}
    )

@app.options("/auth/google/disconnect")
async def options_google_disconnect():
    return Response(status_code=204)

@app.post("/auth/google/disconnect")
async def google_oauth_disconnect(current = Depends(require_user)):
    tenant_slug = current["tenant_slug"]
    if not db_engine:
        raise HTTPException(503, "Database not configured")
    tenant = await fetch_tenant(tenant_slug)
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")

    settings = (tenant.get("settings") or {}).copy()
    for key in [
        "google_access_token",
        "google_refresh_token",
        "google_token_expiry",
        "google_account_email",
        "google_calendar_auth_mode",
    ]:
        settings.pop(key, None)

    async with db_engine.begin() as conn:
        await conn.execute(
            text("UPDATE tenants SET settings = :settings, updated_at = NOW() WHERE slug = :slug"),
            {"settings": json.dumps(settings), "slug": tenant_slug}
        )

    return {"ok": True}


# ── Facebook OAuth endpoints ───────────────────────────────────────────
@app.options("/auth/facebook/connect")
async def options_facebook_connect():
    return Response(status_code=204)

@app.get("/auth/facebook/connect")
async def facebook_oauth_connect(current = Depends(require_user)):
    """Inicia el flujo OAuth de Facebook para conectar una página."""
    app_id = os.getenv("META_APP_ID", "").strip()
    redirect_uri = os.getenv("FACEBOOK_REDIRECT_URI", "").strip()

    if not app_id:
        raise HTTPException(500, "META_APP_ID no configurado")
    if not redirect_uri:
        raise HTTPException(500, "FACEBOOK_REDIRECT_URI no configurado")

    # Generar state con tenant_slug para validación en callback
    state = jwt.encode(
        {
            "tenant_slug": current["tenant_slug"],
            "user_id": current["id"],
            "exp": datetime.now(timezone.utc) + timedelta(minutes=10)
        },
        AUTH_SECRET,
        algorithm="HS256"
    )

    # Permisos necesarios para pages, Instagram, y mensajería
    scope = "pages_show_list,pages_read_engagement,pages_manage_metadata,pages_manage_engagement,pages_messaging,instagram_basic,instagram_manage_messages,instagram_manage_comments"

    auth_url = (
        f"https://www.facebook.com/v20.0/dialog/oauth?"
        f"client_id={app_id}&"
        f"redirect_uri={quote_plus(redirect_uri)}&"
        f"state={state}&"
        f"scope={scope}"
    )

    return {"auth_url": auth_url}


@app.get("/auth/facebook/callback")
async def facebook_oauth_callback(
    code: str = Query(...),
    state: str = Query(...)
):
    """Maneja el callback de Facebook OAuth y guarda los tokens."""
    log.info(f"🔵 Facebook OAuth callback iniciado")

    # Validar state
    try:
        state_data = jwt.decode(state, AUTH_SECRET, algorithms=["HS256"])
        tenant_slug = state_data["tenant_slug"]
        user_id = state_data["user_id"]
        log.info(f"✅ State validado para tenant: {tenant_slug}, user_id: {user_id}")
    except Exception as e:
        log.error(f"❌ Invalid OAuth state: {e}")
        raise HTTPException(400, "Estado OAuth inválido o expirado")

    app_id = os.getenv("META_APP_ID", "").strip()
    app_secret = os.getenv("META_APP_SECRET", "").strip()
    redirect_uri = os.getenv("FACEBOOK_REDIRECT_URI", "").strip()

    if not app_id or not app_secret:
        raise HTTPException(500, "META_APP_ID o META_APP_SECRET no configurados")

    # Intercambiar code por access token
    token_url = (
        f"https://graph.facebook.com/v20.0/oauth/access_token?"
        f"client_id={app_id}&"
        f"redirect_uri={quote_plus(redirect_uri)}&"
        f"client_secret={app_secret}&"
        f"code={code}"
    )

    async with httpx.AsyncClient() as client:
        log.info(f"🔄 Intercambiando code por access token...")
        resp = await client.get(token_url)
        if resp.status_code != 200:
            log.error(f"❌ Facebook token exchange failed: {resp.text}")
            raise HTTPException(400, "Error obteniendo token de Facebook")

        data = resp.json()
        user_access_token = data.get("access_token")

        if not user_access_token:
            log.error(f"❌ No se recibió access token en la respuesta")
            raise HTTPException(400, "No se recibió access token")

        log.info(f"✅ Access token obtenido (primeros 10 chars): {user_access_token[:10]}...")

        # Verificar información del usuario ANTES de intercambiar token
        log.info(f"🔍 Verificando información del usuario...")
        me_url = f"https://graph.facebook.com/v20.0/me?access_token={user_access_token}"
        me_resp = await client.get(me_url)
        fb_user_id = None
        if me_resp.status_code == 200:
            me_data = me_resp.json()
            fb_user_id = me_data.get('id')
            log.info(f"   User ID: {fb_user_id}")
            log.info(f"   Nombre: {me_data.get('name', 'N/A')}")
        else:
            log.warning(f"   No se pudo obtener info del usuario: {me_resp.status_code}")

        # Primero obtener páginas con el token CORTO (antes de intercambiar)
        log.info(f"🔄 Obteniendo páginas con token corto...")
        pages_url_short = f"https://graph.facebook.com/v20.0/me/accounts?access_token={user_access_token}"
        resp_short = await client.get(pages_url_short)
        log.info(f"   Token corto - Status: {resp_short.status_code}")
        log.info(f"   Token corto - Response: {resp_short.text}")

        # Obtener long-lived token
        log.info(f"🔄 Obteniendo long-lived token...")
        long_lived_url = (
            f"https://graph.facebook.com/v20.0/oauth/access_token?"
            f"grant_type=fb_exchange_token&"
            f"client_id={app_id}&"
            f"client_secret={app_secret}&"
            f"fb_exchange_token={user_access_token}"
        )

        resp2 = await client.get(long_lived_url)
        if resp2.status_code == 200:
            long_lived_data = resp2.json()
            old_token = user_access_token
            user_access_token = long_lived_data.get("access_token", user_access_token)
            log.info(f"✅ Long-lived token obtenido")
            log.info(f"   Token cambió: {old_token[:10]}... -> {user_access_token[:10]}...")
        else:
            log.warning(f"⚠️ No se pudo obtener long-lived token, usando token corto")
            log.warning(f"   Response: {resp2.text}")

        # Obtener páginas del usuario (con token long-lived si se obtuvo)
        log.info(f"🔄 Obteniendo páginas de Facebook...")
        pages_url = f"https://graph.facebook.com/v20.0/me/accounts?access_token={user_access_token}"
        resp3 = await client.get(pages_url)

        log.info(f"📊 Respuesta de /me/accounts:")
        log.info(f"   Status: {resp3.status_code}")
        log.info(f"   Response: {resp3.text}")

        if resp3.status_code != 200:
            log.error(f"❌ Error getting pages: {resp3.text}")
            raise HTTPException(400, "Error obteniendo páginas de Facebook")

        pages_data = resp3.json()
        pages = pages_data.get("data", [])

        log.info(f"📋 Se encontraron {len(pages)} página(s) de Facebook")
        for idx, page in enumerate(pages):
            log.info(f"  Página {idx + 1}: {page.get('name')} (ID: {page.get('id')})")

        if not pages:
            log.warning(f"⚠️ /me/accounts devolvió array vacío, intentando extraer de granular_scopes...")

            # Verificar permisos del token y extraer páginas de granular_scopes
            log.info(f"🔍 Verificando permisos del token...")
            debug_url = f"https://graph.facebook.com/debug_token?input_token={user_access_token}&access_token={app_id}|{app_secret}"
            debug_resp = await client.get(debug_url)

            page_ids_from_scopes = []
            if debug_resp.status_code == 200:
                debug_data = debug_resp.json()
                token_data = debug_data.get('data', {})
                log.info(f"📊 Permisos del token: {token_data.get('scopes', [])}")
                granular_scopes = token_data.get('granular_scopes', [])
                log.info(f"📊 Granular scopes: {granular_scopes}")

                # Extraer page_ids de granular_scopes
                for scope in granular_scopes:
                    if scope.get('scope') == 'pages_show_list':
                        page_ids_from_scopes = scope.get('target_ids', [])
                        log.info(f"✅ Encontrados {len(page_ids_from_scopes)} page IDs en granular_scopes: {page_ids_from_scopes}")
                        break

            # Si encontramos page IDs en granular_scopes, obtener info de cada página
            if page_ids_from_scopes:
                log.info(f"🔄 Obteniendo información de {len(page_ids_from_scopes)} páginas directamente...")
                for page_id in page_ids_from_scopes:
                    try:
                        # Obtener info básica de la página
                        page_info_url = f"https://graph.facebook.com/v20.0/{page_id}?fields=id,name,access_token&access_token={user_access_token}"
                        page_resp = await client.get(page_info_url)

                        if page_resp.status_code == 200:
                            page_info = page_resp.json()
                            pages.append(page_info)
                            log.info(f"   ✅ Página obtenida: {page_info.get('name')} (ID: {page_id})")
                        else:
                            log.warning(f"   ⚠️ No se pudo obtener info de página {page_id}: {page_resp.status_code}")
                    except Exception as e:
                        log.warning(f"   ⚠️ Error obteniendo página {page_id}: {e}")

            # Si aún no hay páginas, mostrar error
            if not pages:
                log.error(f"❌ No se encontraron páginas asociadas a esta cuenta")
                raise HTTPException(400, "No se encontraron páginas asociadas a esta cuenta. Verifica que seas administrador de las páginas en Facebook.")

        # Enriquecer TODAS las páginas con Instagram ID y webhook subscription (dentro del contexto HTTP)
        log.info(f"🔄 Enriqueciendo {len(pages)} página(s) con Instagram ID...")

        for idx, page in enumerate(pages, 1):
            page_id = page.get("id")
            page_token = page.get("access_token")
            page_name = page.get("name")

            log.info(f"\n📄 [{idx}/{len(pages)}] Procesando: {page_name} (ID: {page_id})")

            # Obtener Instagram Business Account asociado (si existe)
            ig_account_id = None
            try:
                ig_url = f"https://graph.facebook.com/v20.0/{page_id}?fields=instagram_business_account&access_token={page_token}"
                resp_ig = await client.get(ig_url)
                if resp_ig.status_code == 200:
                    ig_data = resp_ig.json()
                    ig_account = ig_data.get("instagram_business_account")
                    if ig_account:
                        ig_account_id = ig_account.get("id")
                        log.info(f"   ✅ Instagram Business Account: {ig_account_id}")
                    else:
                        log.info(f"   ℹ️  Sin Instagram Business Account")
                else:
                    log.warning(f"   ⚠️  Error obteniendo Instagram: {resp_ig.status_code}")
            except Exception as e:
                log.warning(f"   ⚠️  Error buscando Instagram: {e}")

            # Guardar el ig_account_id en el diccionario de la página
            page['ig_account_id'] = ig_account_id

            # Suscribir la página al webhook
            try:
                subscribe_url = f"https://graph.facebook.com/v20.0/{page_id}/subscribed_apps"
                subscribe_params = {
                    'access_token': page_token,
                    'subscribed_fields': 'feed,messages,messaging_postbacks,message_deliveries,message_reads,messaging_optins,messaging_referrals'
                }

                subscribe_resp = await client.post(subscribe_url, params=subscribe_params)

                if subscribe_resp.status_code == 200:
                    subscribe_result = subscribe_resp.json()
                    if subscribe_result.get('success'):
                        log.info(f"   ✅ Suscrita al webhook")
                    else:
                        log.warning(f"   ⚠️  Suscripción falló: {subscribe_result}")
                else:
                    log.warning(f"   ⚠️  Error al suscribir: {subscribe_resp.status_code}")
            except Exception as e:
                log.warning(f"   ⚠️  Error suscribiendo webhook: {e}")

    # Guardar TODAS las páginas en la tabla facebook_pages
    log.info(f"\n💾 Guardando {len(pages)} página(s) en la base de datos...")

    if db_engine:
        async with db_engine.begin() as conn:
            pages_saved = 0
            pages_updated = 0

            for idx, page in enumerate(pages, 1):
                page_id = page.get("id")
                page_token = page.get("access_token")
                page_name = page.get("name")
                ig_account_id = page.get("ig_account_id")  # Obtener del diccionario enriquecido

                log.info(f"\n💾 [{idx}/{len(pages)}] Guardando: {page_name} (ID: {page_id}, IG: {ig_account_id or 'N/A'})")

                # Verificar si esta página ya existe
                check_result = await conn.execute(
                    text("""
                        SELECT id, is_active FROM facebook_pages
                        WHERE tenant_slug = :tenant AND page_id = :page_id
                    """),
                    {"tenant": tenant_slug, "page_id": page_id}
                )
                existing = check_result.first()

                if existing:
                    # Actualizar página existente
                    await conn.execute(
                        text("""
                            UPDATE facebook_pages
                            SET page_name = :name,
                                page_token = :token,
                                ig_user_id = :ig_id,
                                fb_user_id = :fb_user_id,
                                updated_at = NOW()
                            WHERE tenant_slug = :tenant AND page_id = :page_id
                        """),
                        {
                            "tenant": tenant_slug,
                            "page_id": page_id,
                            "name": page_name,
                            "token": page_token,
                            "ig_id": ig_account_id,
                            "fb_user_id": fb_user_id
                        }
                    )
                    log.info(f"   🔄 Página actualizada (is_active={existing[1]})")
                    pages_updated += 1
                else:
                    # Insertar nueva página
                    # La primera página se marca como activa por defecto
                    is_active = (idx == 1)

                    # Pre-llenar settings iniciales para onboarding
                    initial_settings = {
                        "brand": page_name,
                        "tone": "amigable y profesional",
                        "products": "",
                        "hours": "",
                        "policies": "",
                        "bot_off_message": "El asistente está en pausa. Escríbenos por WhatsApp o envíanos un correo y te respondemos enseguida."
                    }

                    await conn.execute(
                        text("""
                            INSERT INTO facebook_pages
                            (tenant_slug, page_id, page_name, page_token, ig_user_id, fb_user_id, is_active, page_settings)
                            VALUES (:tenant, :page_id, :name, :token, :ig_id, :fb_user_id, :is_active, :settings)
                        """),
                        {
                            "tenant": tenant_slug,
                            "page_id": page_id,
                            "name": page_name,
                            "token": page_token,
                            "ig_id": ig_account_id,
                            "fb_user_id": fb_user_id,
                            "is_active": is_active,
                            "settings": json.dumps(initial_settings)
                        }
                    )
                    log.info(f"   ✅ Página guardada (is_active={is_active}) con settings iniciales")
                    pages_saved += 1

                if ig_account_id:
                    synthetic_page_id = f"ig:{ig_account_id}"
                    duplicate_result = await conn.execute(
                        text("""
                            SELECT id, is_active, page_settings
                            FROM facebook_pages
                            WHERE tenant_slug = :tenant
                              AND page_id = :synthetic_page_id
                              AND page_id != :page_id
                            LIMIT 1
                        """),
                        {
                            "tenant": tenant_slug,
                            "synthetic_page_id": synthetic_page_id,
                            "page_id": page_id,
                        }
                    )
                    duplicate = duplicate_result.first()
                    if duplicate:
                        duplicate_was_active = bool(duplicate[1])
                        duplicate_settings = duplicate[2] or {}
                        if duplicate_was_active:
                            await conn.execute(
                                text("""
                                    UPDATE facebook_pages
                                    SET is_active = FALSE, updated_at = NOW()
                                    WHERE tenant_slug = :tenant
                                """),
                                {"tenant": tenant_slug}
                            )
                            await conn.execute(
                                text("""
                                    UPDATE facebook_pages
                                    SET is_active = TRUE,
                                        page_settings = COALESCE(page_settings, CAST(:settings AS JSONB)),
                                        updated_at = NOW()
                                    WHERE tenant_slug = :tenant AND page_id = :page_id
                                """),
                                {
                                    "tenant": tenant_slug,
                                    "page_id": page_id,
                                    "settings": json.dumps(duplicate_settings),
                                }
                            )
                        await conn.execute(
                            text("""
                                DELETE FROM facebook_pages
                                WHERE tenant_slug = :tenant AND page_id = :synthetic_page_id
                            """),
                            {"tenant": tenant_slug, "synthetic_page_id": synthetic_page_id}
                        )
                        log.info(f"   🔗 Instagram directo fusionado con la página {page_id}")

            log.info(f"\n✅ Resumen:")
            log.info(f"   - Páginas nuevas: {pages_saved}")
            log.info(f"   - Páginas actualizadas: {pages_updated}")
            log.info(f"   - Total: {len(pages)}")

            # Guardar fb_user_id en settings del tenant para filtrado posterior
            if fb_user_id:
                log.info(f"\n💾 Guardando fb_user_id en tenant settings...")
                result = await conn.execute(
                    text("SELECT settings FROM tenants WHERE slug = :slug"),
                    {"slug": tenant_slug}
                )
                row = result.first()
                if row:
                    settings = row[0] or {}
                    settings['fb_user_id'] = fb_user_id
                    await conn.execute(
                        text("UPDATE tenants SET settings = :settings WHERE slug = :slug"),
                        {"settings": json.dumps(settings), "slug": tenant_slug}
                    )
                    log.info(f"   ✅ fb_user_id guardado en settings")
    else:
        log.error(f"❌ db_engine no disponible, no se pudo guardar la configuración")

    # Redirigir al dashboard con éxito
    # Si hay páginas nuevas, activar onboarding
    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173")
    onboarding_param = "&onboarding=true" if pages_saved > 0 else ""
    log.info(f"🎉 Facebook OAuth completado exitosamente. Redirigiendo a {frontend_url}/dashboard")
    return Response(
        status_code=302,
        headers={"Location": f"{frontend_url}/dashboard?facebook_connected=true{onboarding_param}"}
    )


@app.options("/auth/instagram/connect")
async def options_instagram_connect():
    return Response(status_code=204)

@app.get("/auth/instagram/connect")
async def instagram_oauth_connect(current = Depends(require_user)):
    """Inicia Instagram Login para conectar una cuenta profesional sin página de Facebook."""
    app_id = (
        os.getenv("META_INSTAGRAM_APP_ID", "").strip()
        or os.getenv("META_APP_ID", "").strip()
    )
    redirect_uri = (
        os.getenv("INSTAGRAM_REDIRECT_URI", "").strip()
        or os.getenv("INSTAGRAM_LOGIN_REDIRECT_URI", "").strip()
    )

    if not app_id:
        raise HTTPException(500, "META_INSTAGRAM_APP_ID o META_APP_ID no configurado")
    if not redirect_uri:
        raise HTTPException(500, "INSTAGRAM_REDIRECT_URI no configurado")

    state = jwt.encode(
        {
            "tenant_slug": current["tenant_slug"],
            "user_id": current["id"],
            "exp": datetime.now(timezone.utc) + timedelta(minutes=10)
        },
        AUTH_SECRET,
        algorithm="HS256"
    )

    scopes = os.getenv(
        "INSTAGRAM_OAUTH_SCOPES",
        "instagram_business_basic,instagram_business_manage_messages,instagram_business_manage_comments"
    ).strip()

    params = urlencode({
        "enable_fb_login": "0",
        "force_authentication": "1",
        "client_id": app_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scopes,
        "state": state,
    })

    return {"auth_url": f"https://www.instagram.com/oauth/authorize?{params}"}


@app.get("/auth/instagram/callback")
async def instagram_oauth_callback(
    code: str = Query(...),
    state: str = Query(...)
):
    """Maneja Instagram Login y guarda el token de la cuenta profesional."""
    log.info("Instagram OAuth callback iniciado")

    try:
        state_data = jwt.decode(state, AUTH_SECRET, algorithms=["HS256"])
        tenant_slug = state_data["tenant_slug"]
        user_id = state_data["user_id"]
        log.info(f"State Instagram validado para tenant: {tenant_slug}, user_id: {user_id}")
    except Exception as e:
        log.error(f"Invalid Instagram OAuth state: {e}")
        raise HTTPException(400, "Estado OAuth inválido o expirado")

    app_id = (
        os.getenv("META_INSTAGRAM_APP_ID", "").strip()
        or os.getenv("META_APP_ID", "").strip()
    )
    app_secret = (
        os.getenv("META_INSTAGRAM_APP_SECRET", "").strip()
        or os.getenv("META_APP_SECRET", "").strip()
    )
    redirect_uri = (
        os.getenv("INSTAGRAM_REDIRECT_URI", "").strip()
        or os.getenv("INSTAGRAM_LOGIN_REDIRECT_URI", "").strip()
    )

    if not app_id or not app_secret:
        raise HTTPException(500, "META_INSTAGRAM_APP_ID/META_APP_SECRET no configurados")
    if not redirect_uri:
        raise HTTPException(500, "INSTAGRAM_REDIRECT_URI no configurado")

    async with httpx.AsyncClient(timeout=20.0) as client:
        token_resp = await client.post(
            "https://api.instagram.com/oauth/access_token",
            data={
                "client_id": app_id,
                "client_secret": app_secret,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
                "code": code,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if token_resp.status_code != 200:
            log.error(f"Instagram token exchange failed: {token_resp.text}")
            raise HTTPException(400, "Error obteniendo token de Instagram")

        token_data = token_resp.json()
        access_token = token_data.get("access_token")
        ig_user_id = str(token_data.get("user_id") or "")

        if not access_token:
            raise HTTPException(400, "Instagram no devolvió access token")

        long_lived_resp = await client.get(
            f"{INSTAGRAM_GRAPH}/access_token",
            params={
                "grant_type": "ig_exchange_token",
                "client_secret": app_secret,
                "access_token": access_token,
            },
        )
        if long_lived_resp.status_code == 200:
            long_lived_data = long_lived_resp.json()
            access_token = long_lived_data.get("access_token", access_token)
            log.info("Long-lived Instagram token obtenido")
        else:
            log.warning(f"No se pudo obtener long-lived Instagram token: {long_lived_resp.text}")

        profile_fields = "id,username,name,profile_picture_url,followers_count,follows_count,media_count"
        profile_resp = await client.get(
            f"{INSTAGRAM_GRAPH}/me",
            params={"fields": profile_fields, "access_token": access_token},
        )
        if profile_resp.status_code != 200:
            log.warning(f"Instagram profile full fields failed: {profile_resp.text}")
            profile_resp = await client.get(
                f"{INSTAGRAM_GRAPH}/me",
                params={"fields": "id,username", "access_token": access_token},
            )

        if profile_resp.status_code != 200:
            log.error(f"Instagram profile fetch failed: {profile_resp.text}")
            raise HTTPException(400, "Error obteniendo perfil de Instagram")

        profile = profile_resp.json()
        ig_user_id = str(profile.get("id") or ig_user_id)
        username = profile.get("username") or ""
        display_name = profile.get("name") or username or f"Instagram {ig_user_id}"

    if not ig_user_id:
        raise HTTPException(400, "Instagram no devolvió ID de usuario")
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    synthetic_page_id = f"ig:{ig_user_id}"
    pages_saved = 0

    async with db_engine.begin() as conn:
        check_result = await conn.execute(
            text("""
                SELECT id, is_active FROM facebook_pages
                WHERE tenant_slug = :tenant AND page_id = :page_id
            """),
            {"tenant": tenant_slug, "page_id": synthetic_page_id}
        )
        existing = check_result.first()

        if existing:
            await conn.execute(
                text("""
                    UPDATE facebook_pages
                    SET page_name = :name,
                        page_token = :token,
                        ig_user_id = :ig_id,
                        updated_at = NOW()
                    WHERE tenant_slug = :tenant AND page_id = :page_id
                """),
                {
                    "tenant": tenant_slug,
                    "page_id": synthetic_page_id,
                    "name": display_name,
                    "token": access_token,
                    "ig_id": ig_user_id,
                }
            )
        else:
            active_result = await conn.execute(
                text("SELECT COUNT(*) FROM facebook_pages WHERE tenant_slug = :tenant AND is_active = true"),
                {"tenant": tenant_slug}
            )
            active_count = active_result.scalar() or 0
            initial_settings = {
                "brand": display_name,
                "tone": "amigable y profesional",
                "products": "",
                "hours": "",
                "policies": "",
                "bot_off_message": "El asistente está en pausa. Escríbenos por WhatsApp o envíanos un correo y te respondemos enseguida."
            }
            await conn.execute(
                text("""
                    INSERT INTO facebook_pages
                    (tenant_slug, page_id, page_name, page_token, ig_user_id, fb_user_id, is_active, page_settings)
                    VALUES (:tenant, :page_id, :name, :token, :ig_id, NULL, :is_active, :settings)
                """),
                {
                    "tenant": tenant_slug,
                    "page_id": synthetic_page_id,
                    "name": display_name,
                    "token": access_token,
                    "ig_id": ig_user_id,
                    "is_active": active_count == 0,
                    "settings": json.dumps(initial_settings),
                }
            )
            pages_saved = 1

        tenant_result = await conn.execute(
            text("SELECT settings FROM tenants WHERE slug = :slug"),
            {"slug": tenant_slug}
        )
        tenant_row = tenant_result.first()
        settings = tenant_row[0] if tenant_row and tenant_row[0] else {}
        settings["instagram_login_user_id"] = ig_user_id
        settings["instagram_login_username"] = username
        settings["instagram_login_connected_at"] = datetime.now(timezone.utc).isoformat()
        await conn.execute(
            text("""
                UPDATE tenants
                SET settings = CAST(:settings AS JSONB),
                    updated_at = NOW()
                WHERE slug = :slug
            """),
            {"settings": json.dumps(settings), "slug": tenant_slug}
        )

    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173")
    onboarding_param = "&onboarding=true" if pages_saved > 0 else ""
    return Response(
        status_code=302,
        headers={"Location": f"{frontend_url}/dashboard?instagram_connected=true{onboarding_param}"}
    )


@app.options("/auth/facebook/disconnect")
async def options_facebook_disconnect():
    return Response(status_code=204)

@app.post("/auth/facebook/disconnect")
async def facebook_oauth_disconnect(current = Depends(require_user)):
    """Desconecta la cuenta de Facebook del tenant."""
    tenant_slug = current["tenant_slug"]

    if db_engine:
        async with db_engine.begin() as conn:
            # Obtener fb_user_id del tenant
            result = await conn.execute(
                text("SELECT settings FROM tenants WHERE slug = :slug"),
                {"slug": tenant_slug}
            )
            row = result.first()
            current_settings = row[0] if row and row[0] else {}
            fb_user_id = current_settings.get("fb_user_id")

            # Eliminar todas las páginas de Facebook de este usuario
            if fb_user_id:
                await conn.execute(
                    text("DELETE FROM facebook_pages WHERE fb_user_id = :fb_user_id"),
                    {"fb_user_id": fb_user_id}
                )
            await conn.execute(
                text("DELETE FROM facebook_pages WHERE tenant_slug = :tenant AND page_id LIKE 'ig:%'"),
                {"tenant": tenant_slug}
            )

            # Remover credenciales de Facebook/Instagram de settings
            current_settings.pop("fb_page_id", None)
            current_settings.pop("fb_page_token", None)
            current_settings.pop("fb_page_name", None)
            current_settings.pop("ig_user_id", None)
            current_settings.pop("ig_user_ids", None)
            current_settings.pop("fb_user_id", None)
            current_settings.pop("instagram_login_user_id", None)
            current_settings.pop("instagram_login_username", None)
            current_settings.pop("instagram_login_connected_at", None)

            # Guardar settings actualizados
            await conn.execute(
                text("""
                    UPDATE tenants
                    SET settings = CAST(:settings AS JSONB),
                        updated_at = NOW()
                    WHERE slug = :slug
                """),
                {
                    "settings": json.dumps(current_settings),
                    "slug": tenant_slug
                }
            )

    return {"success": True, "message": "Facebook desconectado correctamente"}


@app.get("/auth/facebook/pages")
async def facebook_list_pages(current = Depends(require_user)):
    """Lista las páginas de Facebook del usuario actual de Facebook (filtrado por fb_user_id)."""
    tenant_slug = current["tenant_slug"]
    user_role = current.get("role", "user")

    if not db_engine:
        return {"pages": []}

    async with db_engine.begin() as conn:
        duplicate_result = await conn.execute(
            text("""
                SELECT direct.page_id, linked.page_id, direct.is_active, direct.page_settings
                FROM facebook_pages direct
                JOIN facebook_pages linked
                  ON linked.tenant_slug = direct.tenant_slug
                 AND linked.page_id NOT LIKE 'ig:%'
                 AND (
                    linked.ig_user_id = direct.ig_user_id
                    OR (
                        linked.ig_user_id IS NOT NULL
                        AND lower(regexp_replace(coalesce(linked.page_name, ''), '[^a-zA-Z0-9]+', '', 'g')) =
                            lower(regexp_replace(coalesce(direct.page_name, ''), '[^a-zA-Z0-9]+', '', 'g'))
                    )
                 )
                WHERE direct.tenant_slug = :tenant
                  AND direct.page_id LIKE 'ig:%'
            """),
            {"tenant": tenant_slug}
        )
        duplicate_rows = duplicate_result.fetchall()
        for duplicate_row in duplicate_rows:
            direct_page_id = duplicate_row[0]
            linked_page_id = duplicate_row[1]
            direct_was_active = bool(duplicate_row[2])
            direct_settings = duplicate_row[3] or {}

            if direct_was_active:
                await conn.execute(
                    text("""
                        UPDATE facebook_pages
                        SET is_active = FALSE, updated_at = NOW()
                        WHERE tenant_slug = :tenant
                    """),
                    {"tenant": tenant_slug}
                )
                await conn.execute(
                    text("""
                        UPDATE facebook_pages
                        SET is_active = TRUE,
                            page_settings = COALESCE(page_settings, CAST(:settings AS JSONB)),
                            updated_at = NOW()
                        WHERE tenant_slug = :tenant AND page_id = :page_id
                    """),
                    {
                        "tenant": tenant_slug,
                        "page_id": linked_page_id,
                        "settings": json.dumps(direct_settings),
                    }
                )

            await conn.execute(
                text("""
                    DELETE FROM facebook_pages
                    WHERE tenant_slug = :tenant AND page_id = :page_id
                """),
                {"tenant": tenant_slug, "page_id": direct_page_id}
            )

    async with db_engine.connect() as conn:
        # Obtener fb_user_id del tenant
        tenant_result = await conn.execute(
            text("SELECT settings FROM tenants WHERE slug = :slug"),
            {"slug": tenant_slug}
        )
        tenant_row = tenant_result.first()
        fb_user_id = None
        if tenant_row and tenant_row[0]:
            settings = tenant_row[0]
            fb_user_id = settings.get('fb_user_id')

        # Filtrar páginas por fb_user_id del tenant
        # Solo muestra las páginas de LA CUENTA DE FACEBOOK conectada
        if fb_user_id:
            result = await conn.execute(
                text("""
                    SELECT id, page_id, page_name, ig_user_id, is_active, created_at, updated_at, tenant_slug, page_settings
                    FROM facebook_pages
                    WHERE fb_user_id = :fb_user_id
                       OR (tenant_slug = :tenant AND page_id LIKE 'ig:%')
                    ORDER BY created_at ASC
                """),
                {"fb_user_id": fb_user_id, "tenant": tenant_slug}
            )
        else:
            # Si no hay fb_user_id, fallback al filtro antiguo por tenant
            result = await conn.execute(
                text("""
                    SELECT id, page_id, page_name, ig_user_id, is_active, created_at, updated_at, tenant_slug, page_settings
                    FROM facebook_pages
                    WHERE tenant_slug = :tenant
                    ORDER BY created_at ASC
                """),
                {"tenant": tenant_slug}
            )
        rows = result.fetchall()

    raw_pages = []
    for row in rows:
        raw_pages.append({
            "id": row[0],
            "page_id": row[1],
            "page_name": row[2],
            "ig_user_id": row[3],
            "is_active": row[4],
            "created_at": row[5].isoformat() if row[5] else None,
            "updated_at": row[6].isoformat() if row[6] else None,
            "tenant_slug": row[7],
            "page_settings": row[8] or {},
        })

    linked_ig_ids = {
        page["ig_user_id"]
        for page in raw_pages
        if page.get("ig_user_id") and not str(page.get("page_id", "")).startswith("ig:")
    }
    linked_ig_names = {
        "".join(ch for ch in str(page.get("page_name") or "").lower() if ch.isalnum())
        for page in raw_pages
        if page.get("ig_user_id") and not str(page.get("page_id", "")).startswith("ig:")
    }
    active_direct_ig_ids = {
        page["ig_user_id"]
        for page in raw_pages
        if page.get("is_active") and str(page.get("page_id", "")).startswith("ig:") and page.get("ig_user_id")
    }
    active_direct_ig_names = {
        "".join(ch for ch in str(page.get("page_name") or "").lower() if ch.isalnum())
        for page in raw_pages
        if page.get("is_active") and str(page.get("page_id", "")).startswith("ig:")
    }

    pages = []
    for page in raw_pages:
        is_direct_instagram = str(page.get("page_id", "")).startswith("ig:")
        normalized_name = "".join(ch for ch in str(page.get("page_name") or "").lower() if ch.isalnum())
        if is_direct_instagram and (
            page.get("ig_user_id") in linked_ig_ids
            or normalized_name in linked_ig_names
        ):
            continue
        if not is_direct_instagram and (
            page.get("ig_user_id") in active_direct_ig_ids
            or normalized_name in active_direct_ig_names
        ):
            page["is_active"] = True
        pages.append(page)

    return {"pages": pages}


@app.get("/auth/instagram/profile/{ig_user_id}")
async def instagram_get_profile(ig_user_id: str, current = Depends(require_user)):
    """
    Obtiene el perfil completo de Instagram usando la Graph API.
    Retorna: username, name, biography, followers_count, follows_count, media_count, profile_picture_url
    """
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    tenant_slug = current["tenant_slug"]

    async with db_engine.connect() as conn:
        # Obtener el token desde la página de Facebook o desde Instagram Login directo.
        result = await conn.execute(
            text("""
                SELECT page_token, page_id FROM facebook_pages
                WHERE ig_user_id = :ig_user_id AND tenant_slug = :tenant
                LIMIT 1
            """),
            {"ig_user_id": ig_user_id, "tenant": tenant_slug}
        )
        row = result.first()
        if not row or not row[0]:
            raise HTTPException(404, "Instagram account not found or no access token")

        page_token = row[0]
        page_id = row[1]

    # Llamar a la Graph API correcta según el tipo de token.
    fields = "id,username,name,biography,followers_count,follows_count,media_count,profile_picture_url"
    if str(page_id).startswith("ig:"):
        url = f"{INSTAGRAM_GRAPH}/me?fields={fields}&access_token={page_token}"
    else:
        url = f"{GRAPH}/{ig_user_id}?fields={fields}&access_token={page_token}"

    import httpx
    async with httpx.AsyncClient() as client:
        resp = await client.get(url)
        if resp.status_code != 200 and str(page_id).startswith("ig:"):
            fallback_url = f"{INSTAGRAM_GRAPH}/me?fields=id,username&access_token={page_token}"
            resp = await client.get(fallback_url)

        if resp.status_code != 200:
            raise HTTPException(500, f"Error fetching Instagram profile: {resp.text}")

        profile_data = resp.json()

    return {
        "profile": profile_data
    }


@app.get("/auth/instagram/media/{ig_user_id}")
async def instagram_get_media(ig_user_id: str, limit: int = 12, current = Depends(require_user)):
    """
    Obtiene la lista de medios (publicaciones) de Instagram.
    Retorna: id, caption, media_type, media_url, permalink, thumbnail_url, timestamp, username
    """
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    tenant_slug = current["tenant_slug"]

    async with db_engine.connect() as conn:
        # Obtener el token desde la página de Facebook o desde Instagram Login directo.
        result = await conn.execute(
            text("""
                SELECT page_token, page_id FROM facebook_pages
                WHERE ig_user_id = :ig_user_id AND tenant_slug = :tenant
                LIMIT 1
            """),
            {"ig_user_id": ig_user_id, "tenant": tenant_slug}
        )
        row = result.first()
        if not row or not row[0]:
            raise HTTPException(404, "Instagram account not found or no access token")

        page_token = row[0]
        page_id = row[1]

    # Llamar a la Graph API para obtener medios
    # Primero obtener la lista de media IDs
    is_instagram_login = str(page_id).startswith("ig:")
    if is_instagram_login:
        media_url = f"{INSTAGRAM_GRAPH}/me/media?limit={limit}&access_token={page_token}"
    else:
        media_url = f"{GRAPH}/{ig_user_id}/media?limit={limit}&access_token={page_token}"

    import httpx
    async with httpx.AsyncClient() as client:
        resp = await client.get(media_url)

        if resp.status_code != 200:
            raise HTTPException(500, f"Error fetching Instagram media: {resp.text}")

        media_list_data = resp.json()
        media_ids = media_list_data.get("data", [])

        # Obtener detalles de cada media
        media_details = []
        fields = "id,caption,media_type,media_url,permalink,thumbnail_url,timestamp,username"

        for media_item in media_ids:
            media_id = media_item.get("id")
            if media_id:
                graph_base = INSTAGRAM_GRAPH if is_instagram_login else GRAPH
                detail_url = f"{graph_base}/{media_id}?fields={fields}&access_token={page_token}"
                detail_resp = await client.get(detail_url)

                if detail_resp.status_code == 200:
                    media_details.append(detail_resp.json())

    return {
        "media": media_details,
        "count": len(media_details)
    }


@app.post("/auth/facebook/pages/{page_id}/activate")
async def facebook_activate_page(page_id: str, current = Depends(require_user)):
    """Activa una página específica y desactiva las demás para el tenant."""
    tenant_slug = current["tenant_slug"]

    if not db_engine:
        raise HTTPException(503, "Database not configured")

    async with db_engine.begin() as conn:
        # Verificar que la página pertenece al tenant
        result = await conn.execute(
            text("""
                SELECT id FROM facebook_pages
                WHERE tenant_slug = :tenant AND page_id = :page_id
            """),
            {"tenant": tenant_slug, "page_id": page_id}
        )
        if not result.first():
            raise HTTPException(404, "Página no encontrada")

        # Desactivar todas las páginas del tenant
        await conn.execute(
            text("""
                UPDATE facebook_pages
                SET is_active = FALSE, updated_at = NOW()
                WHERE tenant_slug = :tenant
            """),
            {"tenant": tenant_slug}
        )

        # Activar la página seleccionada
        await conn.execute(
            text("""
                UPDATE facebook_pages
                SET is_active = TRUE, updated_at = NOW()
                WHERE tenant_slug = :tenant AND page_id = :page_id
            """),
            {"tenant": tenant_slug, "page_id": page_id}
        )

    return {"success": True, "message": f"Página {page_id} activada"}


@app.get("/auth/facebook/tenants")
async def facebook_list_tenants(current = Depends(require_user)):
    """Lista todos los tenants disponibles (solo para admin/superusers)."""
    user_role = current.get("role", "user")

    # Solo permitir a usuarios con rol admin o si es acid-ia (tenant principal)
    if user_role != "admin" and not is_acidia_admin(current):
        # Usuario normal solo ve su propio tenant
        if not db_engine:
            return {"tenants": []}

        async with db_engine.connect() as conn:
            result = await conn.execute(
                text("SELECT slug, name FROM tenants WHERE slug = :slug"),
                {"slug": current["tenant_slug"]}
            )
            row = result.first()
            if row:
                return {"tenants": [{"slug": row[0], "name": row[1]}]}
            return {"tenants": []}

    # Admin puede ver todos los tenants
    if not db_engine:
        return {"tenants": []}

    async with db_engine.connect() as conn:
        result = await conn.execute(
            text("SELECT slug, name FROM tenants ORDER BY name")
        )
        rows = result.fetchall()

    tenants = [{"slug": row[0], "name": row[1]} for row in rows]
    return {"tenants": tenants}


@app.post("/auth/facebook/pages/{page_id}/assign-tenant")
async def facebook_assign_page_to_tenant(
    page_id: str,
    tenant_slug: str = Body(..., embed=True),
    current = Depends(require_user)
):
    """Asigna una página de Facebook a un tenant específico."""
    user_role = current.get("role", "user")

    # Verificar que el usuario tenga permiso
    if user_role != "admin" and current["tenant_slug"] != tenant_slug and not is_acidia_admin(current):
        raise HTTPException(403, "No tienes permiso para asignar páginas a este tenant")

    if not db_engine:
        raise HTTPException(503, "Database not configured")

    async with db_engine.begin() as conn:
        # Verificar que la página existe
        result = await conn.execute(
            text("SELECT id FROM facebook_pages WHERE page_id = :page_id"),
            {"page_id": page_id}
        )
        if not result.first():
            raise HTTPException(404, "Página no encontrada")

        # Verificar que el tenant existe
        tenant_result = await conn.execute(
            text("SELECT slug FROM tenants WHERE slug = :slug"),
            {"slug": tenant_slug}
        )
        if not tenant_result.first():
            raise HTTPException(404, f"Tenant '{tenant_slug}' no encontrado")

        # Actualizar el tenant de la página
        await conn.execute(
            text("""
                UPDATE facebook_pages
                SET tenant_slug = :tenant_slug, updated_at = NOW()
                WHERE page_id = :page_id
            """),
            {"tenant_slug": tenant_slug, "page_id": page_id}
        )

    return {"success": True, "message": f"Página asignada a tenant '{tenant_slug}'"}


@app.put("/auth/facebook/pages/{page_id}/settings")
async def facebook_update_page_settings(
    page_id: str,
    settings: dict = Body(..., embed=True),
    current = Depends(require_user)
):
    """Actualiza la configuración específica de una página de Facebook."""
    tenant_slug = current["tenant_slug"]
    reject_secret_settings_patch(settings)

    if not db_engine:
        raise HTTPException(503, "Database not configured")

    async with db_engine.begin() as conn:
        # Verificar que la página/cuenta pertenece al tenant activo.
        result = await conn.execute(
            text("""
                SELECT id FROM facebook_pages
                WHERE page_id = :page_id AND tenant_slug = :tenant
            """),
            {"page_id": page_id, "tenant": tenant_slug}
        )
        if not result.first():
            raise HTTPException(404, "Página no encontrada o no tienes permiso")

        # Actualizar los settings de la página
        await conn.execute(
            text("""
                UPDATE facebook_pages
                SET page_settings = :settings, updated_at = NOW()
                WHERE page_id = :page_id AND tenant_slug = :tenant
            """),
            {"page_id": page_id, "tenant": tenant_slug, "settings": json.dumps(settings)}
        )

    return {"success": True, "message": "Configuración de página actualizada"}


@app.get("/auth/facebook/pages/{page_id}/settings")
async def facebook_get_page_settings(
    page_id: str,
    current = Depends(require_user)
):
    """Obtiene la configuración específica de una página de Facebook."""
    tenant_slug = current["tenant_slug"]

    if not db_engine:
        raise HTTPException(503, "Database not configured")

    async with db_engine.connect() as conn:
        # Obtener settings de la página/cuenta del tenant.
        result = await conn.execute(
            text("""
                SELECT page_settings FROM facebook_pages
                WHERE page_id = :page_id AND tenant_slug = :tenant
            """),
            {"page_id": page_id, "tenant": tenant_slug}
        )
        row = result.first()

        if not row:
            raise HTTPException(404, "Página no encontrada")

        return {"settings": sanitize_public_data(row[0] or {})}


# ── Admin endpoints ────────────────────────────────────────────────────
@app.get("/v1/admin/leads", dependencies=[Depends(require_admin)])
async def admin_list_leads(limit: int = 50, offset: int = 0, tenant: str = Query(default="")):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    if not db_engine:
        raise HTTPException(503, "Database not configured")
    q = """
        SELECT id, tenant_slug, session_id, name, method, contact, meta, created_at
        FROM leads
        WHERE (:tenant = '' OR tenant_slug = :tenant)
        ORDER BY created_at DESC
        LIMIT :limit OFFSET :offset
    """
    async with db_engine.connect() as conn:
        rows = (await conn.execute(text(q), {"tenant": tenant, "limit": limit, "offset": offset})).mappings().all()
    return {"items": list(rows)}


@app.post("/v1/admin/users", dependencies=[Depends(require_admin)])
async def admin_create_user(body: UserCreateIn):
    tenant_slug = body.tenant.strip()
    if not valid_slug(tenant_slug):
        raise HTTPException(400, "Invalid tenant slug")
    tenant_obj = await fetch_tenant(tenant_slug)
    if not tenant_obj:
        raise HTTPException(404, "Tenant no encontrado")
    password_hash = hash_password(body.password)
    async with db_engine.begin() as conn:
        await conn.execute(
            text("""
                INSERT INTO users (tenant_slug, email, password_hash)
                VALUES (:tenant, :email, :hash)
                ON CONFLICT (email) DO UPDATE SET
                    tenant_slug = EXCLUDED.tenant_slug,
                    password_hash = EXCLUDED.password_hash,
                    updated_at = NOW()
            """),
            {"tenant": tenant_slug, "email": body.email.strip().lower(), "hash": password_hash}
        )
    return {"ok": True}


@app.post("/v1/admin/users/reset", dependencies=[Depends(require_admin)])
async def admin_reset_users(body: AdminResetUsersIn):
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    tenant_slug = (body.acid_tenant_slug or "acid-ia").strip().lower()
    if not valid_slug(tenant_slug):
        raise HTTPException(400, "acid_tenant_slug inválido")

    acid_email = body.acid_email.strip().lower()
    acid_password_hash = hash_password(body.acid_password)

    async with db_engine.begin() as conn:
        # Garantiza que el tenant exista
        await conn.execute(
            text("""
                INSERT INTO tenants (slug, name, settings)
                VALUES (:slug, :name, '{}'::jsonb)
                ON CONFLICT (slug) DO NOTHING
            """),
            {"slug": tenant_slug, "name": "Acid IA"}
        )

        deleted_users = 0
        if body.purge_all_users:
            deleted_users = await conn.scalar(text("SELECT COUNT(*) FROM users")) or 0
            await conn.execute(text("DELETE FROM users"))

        user_row = (await conn.execute(
            text("""
                INSERT INTO users (tenant_slug, email, password_hash, role)
                VALUES (:tenant_slug, :email, :password_hash, 'admin')
                ON CONFLICT (email) DO UPDATE SET
                    tenant_slug = EXCLUDED.tenant_slug,
                    password_hash = EXCLUDED.password_hash,
                    role = 'admin',
                    updated_at = NOW()
                RETURNING id, email, tenant_slug, role
            """),
            {
                "tenant_slug": tenant_slug,
                "email": acid_email,
                "password_hash": acid_password_hash
            }
        )).mappings().first()

    return {
        "ok": True,
        "purged_all_users": bool(body.purge_all_users),
        "deleted_users_count": int(deleted_users),
        "acid_admin_user": dict(user_row) if user_row else {"email": acid_email, "tenant_slug": tenant_slug, "role": "admin"}
    }


# ── Tenant portal endpoints (auth required) ────────────────────────────
@app.get("/v1/admin/tenant/settings", response_model=TenantSettingsOut)
async def tenant_get_settings(current = Depends(require_user)):
    tenant = await fetch_tenant(current["tenant_slug"])
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    return TenantSettingsOut(
        slug=tenant["slug"],
        name=tenant["name"],
        whatsapp=tenant.get("whatsapp"),
        settings=sanitize_public_data(tenant.get("settings") or {})
    )


@app.options("/v1/admin/tenant/settings")
async def options_tenant_settings():
    return Response(status_code=204)

@app.put("/v1/admin/tenant/settings", response_model=TenantSettingsOut)
async def tenant_update_settings(body: TenantSettingsUpdate, current = Depends(require_user)):
    reject_secret_settings_patch(body.settings)
    tenant_slug = current["tenant_slug"]
    tenant = await fetch_tenant(tenant_slug)
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")

    if body.whatsapp is not None:
        async with db_engine.begin() as conn:
            await conn.execute(
                text("UPDATE tenants SET whatsapp = :wa, updated_at = NOW() WHERE slug = :slug"),
                {"wa": body.whatsapp.strip() if body.whatsapp else None, "slug": tenant_slug}
            )

    if body.settings:
        await merge_tenant_settings(tenant_slug, body.settings)

    tenant_updated = await fetch_tenant(tenant_slug)
    return TenantSettingsOut(
        slug=tenant_updated["slug"],
        name=tenant_updated["name"],
        whatsapp=tenant_updated.get("whatsapp"),
        settings=sanitize_public_data(tenant_updated.get("settings") or {})
    )


@app.get("/v1/admin/messages")
async def tenant_list_messages(
    channel: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    before_id: Optional[int] = Query(default=None),
    page_id: Optional[str] = Query(default=None),
    current = Depends(require_user)
):
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    tenant_slug = current["tenant_slug"]

    # Obtener las páginas conectadas del usuario
    fb_user_id = current.get("fb_user_id")
    tenant = await fetch_tenant(tenant_slug)
    tenant_settings = (tenant.get("settings") or {}) if tenant else {}
    if not fb_user_id:
        fb_user_id = tenant_settings.get("fb_user_id")
    connected_page_ids: list[str] = []

    async with db_engine.connect() as conn:
        if fb_user_id:
            result = await conn.execute(
                text("""
                    SELECT fp.page_id
                    FROM facebook_pages fp
                    JOIN tenants t ON t.slug = fp.tenant_slug
                    WHERE fp.fb_user_id = :fb_user_id
                      AND t.owner_user_id = :user_id
                """),
                {"fb_user_id": fb_user_id, "user_id": current["id"]}
            )
        else:
            result = await conn.execute(
                text("SELECT page_id FROM facebook_pages WHERE tenant_slug = :tenant"),
                {"tenant": tenant_slug}
            )
        connected_page_ids = [row["page_id"] for row in result.mappings().all() if row["page_id"]]

    # Si se especifica page_id, obtener el tenant de esa página
    # Esto permite que un usuario administre múltiples páginas con tenants diferentes
    tenant_filter = tenant_slug

    if page_id:
        async with db_engine.connect() as conn:
            # Obtener el tenant de la página seleccionada
            result = await conn.execute(
                text("SELECT tenant_slug FROM facebook_pages WHERE page_id = :page_id"),
                {"page_id": page_id}
            )
            page_data = result.mappings().first()
            if page_data:
                tenant_filter = page_data["tenant_slug"]
        # Exigir pertenencia explícita. Una lista vacía nunca debe desactivar el control de acceso.
        if page_id not in connected_page_ids:
            raise HTTPException(403, "No tienes acceso a esta página")

    clauses = ["tenant_slug = :tenant"]
    params: Dict[str, Any] = {"tenant": tenant_filter, "limit": limit}

    # Filtrar por páginas conectadas O mensajes sin page_id (históricos)
    if page_id:
        clauses.append("page_id = :page_id")
        params["page_id"] = page_id
    elif connected_page_ids:
        # Mostrar mensajes de páginas conectadas O mensajes antiguos sin page_id
        clauses.append("(page_id = ANY(:connected_pages) OR page_id IS NULL)")
        params["connected_pages"] = connected_page_ids

    if channel:
        clauses.append("channel = :channel")
        params["channel"] = channel
    if before_id:
        clauses.append("id < :before")
        params["before"] = before_id

    where = " AND ".join(clauses)
    q = f"""
        SELECT *
        FROM (
            SELECT id, tenant_slug, session_id, channel, direction, author, content, payload, page_id, created_at
            FROM messages
            WHERE {where}
            ORDER BY id DESC
            LIMIT :limit
        ) AS recent
        ORDER BY id ASC
    """
    async with db_engine.connect() as conn:
        rows = (await conn.execute(text(q), params)).mappings().all()

    return {"items": [dict(row) for row in rows]}


@app.patch("/v1/admin/tenant/settings")
async def update_tenant_settings(
    body: TenantSettingsUpdate,
    current = Depends(require_user)
):
    """Actualizar configuración del tenant (bot_enabled, etc.)."""
    reject_secret_settings_patch(body.settings)
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    tenant_slug = current["tenant_slug"]

    # Obtener settings actuales
    tenant = await fetch_tenant(tenant_slug)
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")

    # Merge settings existentes con los nuevos
    current_settings = tenant.get("settings", {}) or {}
    new_settings = {**current_settings, **body.settings}

    # Actualizar en la base de datos
    async with db_engine.begin() as conn:
        await conn.execute(
            text("UPDATE tenants SET settings = :settings WHERE slug = :slug"),
            {"settings": json.dumps(new_settings), "slug": tenant_slug}
        )

    return {"ok": True, "settings": sanitize_public_data(new_settings)}


@app.get("/v1/admin/google-calendar/settings")
async def get_google_calendar_settings(current = Depends(require_user)):
    tenant_slug = current["tenant_slug"]
    tenant = await fetch_tenant(tenant_slug)
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    cfg = calendar_cfg_from_tenant(tenant)
    settings = (tenant.get("settings") or {}) if tenant else {}
    return {
        "enabled": cfg["enabled"],
        "calendar_id": cfg["calendar_id"],
        "timezone": cfg["timezone"],
        "duration_minutes": cfg["duration_minutes"],
        "collect_fields": cfg["collect_fields"],
        "oauth_client_configured": google_oauth_configured(),
        "service_account_configured": bool(_load_google_service_account_info()),
        "user_connection_configured": google_calendar_has_user_connection(tenant),
        "auth_mode": google_calendar_auth_mode_for_tenant(tenant),
        "google_account_email": (settings.get("google_account_email") or "").strip(),
        "ready": google_calendar_ready_for_tenant(tenant),
    }


@app.put("/v1/admin/google-calendar/settings")
async def put_google_calendar_settings(body: CalendarSettingsUpdate, current = Depends(require_user)):
    tenant_slug = current["tenant_slug"]
    tenant = await fetch_tenant(tenant_slug)
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")

    settings_patch = {
        "google_calendar_enabled": bool(body.enabled),
        "google_calendar_id": (body.calendar_id or "").strip(),
        "booking_timezone": (body.timezone or GOOGLE_CALENDAR_DEFAULT_TZ).strip(),
        "booking_duration_minutes": int(body.duration_minutes),
        "booking_collect_fields": normalize_booking_fields(body.collect_fields),
    }
    await merge_tenant_settings(tenant_slug, settings_patch)
    updated = await fetch_tenant(tenant_slug)
    cfg = calendar_cfg_from_tenant(updated)
    return {
        "ok": True,
        "enabled": cfg["enabled"],
        "calendar_id": cfg["calendar_id"],
        "timezone": cfg["timezone"],
        "duration_minutes": cfg["duration_minutes"],
        "collect_fields": cfg["collect_fields"],
        "service_account_configured": bool(_load_google_service_account_info()),
        "oauth_client_configured": google_oauth_configured(),
        "user_connection_configured": google_calendar_has_user_connection(updated),
        "auth_mode": google_calendar_auth_mode_for_tenant(updated),
        "google_account_email": (((updated or {}).get("settings") or {}).get("google_account_email") or "").strip(),
        "ready": google_calendar_ready_for_tenant(updated),
    }


@app.get("/v1/admin/google-calendar/calendars")
async def get_google_calendar_list(current = Depends(require_user)):
    tenant_slug = current["tenant_slug"]
    tenant = await fetch_tenant(tenant_slug)
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")

    try:
        calendars = await list_google_calendars_for_tenant(tenant)
    except RuntimeError as e:
        raise HTTPException(400, str(e))

    return {
        "connected": google_calendar_has_user_connection(tenant),
        "auth_mode": google_calendar_auth_mode_for_tenant(tenant),
        "calendars": calendars,
    }


@app.post("/v1/admin/messages/send")
async def admin_send_message(
    body: AdminSendMessageIn,
    current = Depends(require_user)
):
    """Enviar un mensaje desde el dashboard de admin a una conversación existente."""
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    session_id = body.session_id.strip()
    message = body.message.strip()

    if not session_id or not message:
        raise HTTPException(400, "session_id y message son requeridos")

    # Parsear session_id para extraer información
    # Formatos: fb:{tenant}:{psid} | ig:{tenant}:{psid} | wa:{phone}
    parts = session_id.split(":")
    if len(parts) < 2:
        raise HTTPException(400, f"session_id inválido: {session_id}")

    platform = parts[0]  # fb, ig o wa
    tenant_slug = current["tenant_slug"]

    # ── WhatsApp: responder vía Twilio ─────────────────────────────────
    if platform == "wa":
        phone_part = parts[1] if len(parts) > 1 else ""
        to_e164 = f"+{phone_part}" if not phone_part.startswith("+") else phone_part
        try:
            await twilio_send_whatsapp(tenant_slug, to_e164, message)
        except Exception as e:
            raise HTTPException(500, f"Error enviando WhatsApp: {e}")
        if db_engine:
            async with db_engine.begin() as conn:
                await conn.execute(
                    text("""INSERT INTO messages (tenant_slug, session_id, channel, direction, author, content, payload)
                            VALUES (:tenant, :sid, 'whatsapp', 'out', 'admin', :content, :payload)"""),
                    {"tenant": tenant_slug, "sid": session_id, "content": message,
                     "payload": json.dumps({"admin_reply": True})}
                )
        return {"ok": True, "platform": "wa", "to": to_e164}

    # ── Facebook / Instagram ───────────────────────────────────────────
    if len(parts) < 3:
        raise HTTPException(400, f"session_id inválido: {session_id}")
    tenant_slug = parts[1]
    recipient_id = parts[2]

    # Verificar que el usuario tiene acceso a este tenant
    if tenant_slug != current["tenant_slug"]:
        # Verificar si tiene acceso via página
        if body.page_id:
            async with db_engine.connect() as conn:
                result = await conn.execute(
                    text("SELECT tenant_slug FROM facebook_pages WHERE page_id = :page_id AND fb_user_id = :fb_user_id"),
                    {"page_id": body.page_id, "fb_user_id": current.get("fb_user_id")}
                )
                page_data = result.mappings().first()
                if not page_data or page_data["tenant_slug"] != tenant_slug:
                    raise HTTPException(403, "No tienes acceso a este tenant")
        else:
            raise HTTPException(403, "No tienes acceso a este tenant")

    # Resolver page_id/token correcto para esta sesión (evita PSID inválido al usar otra página)
    page_id = body.page_id
    if not page_id and db_engine:
        async with db_engine.connect() as conn:
            last_page = await conn.execute(
                text("""
                    SELECT page_id
                    FROM messages
                    WHERE session_id = :sid AND page_id IS NOT NULL
                    ORDER BY id DESC
                    LIMIT 1
                """),
                {"sid": session_id}
            )
            row = last_page.first()
            if row and row[0]:
                page_id = row[0]

    target_page = None
    if page_id:
        target_page = await get_facebook_page_by_id(page_id, tenant_slug)
        if not target_page:
            raise HTTPException(400, f"No se encontró la página {page_id} para este tenant")
    else:
        target_page = await get_active_facebook_page(tenant_slug)

    if not target_page:
        raise HTTPException(400, f"No hay página de Facebook activa para el tenant '{tenant_slug}'")

    page_token = target_page["page_token"]
    page_id = target_page["page_id"]

    if not page_token:
        raise HTTPException(400, "Falta page_token para enviar mensajes")

    if len(parts) >= 4 and parts[2] == "comment":
        comment_id = parts[3]
        try:
            if platform == "ig":
                result = await ig_reply_comment(page_token, comment_id, message)
                channel_label = "instagram_comment"
            else:
                result = await fb_reply_comment(page_token, comment_id, message)
                channel_label = "facebook_comment"

            async with db_engine.begin() as conn:
                await conn.execute(
                    text("""
                        INSERT INTO messages (tenant_slug, session_id, channel, direction, author, content, payload, page_id)
                        VALUES (:tenant, :session_id, :channel, 'out', 'admin', :content, :payload, :page_id)
                    """),
                    {
                        "tenant": tenant_slug,
                        "session_id": session_id,
                        "channel": channel_label,
                        "content": message,
                        "payload": json.dumps({"admin_reply": True, "meta_response": result, "comment_id": comment_id}),
                        "page_id": page_id
                    }
                )

            return {
                "ok": True,
                "message": "Comentario publicado correctamente",
                "comment_id": comment_id,
                "platform": platform,
                "meta_response": result,
            }
        except Exception as e:
            raise HTTPException(500, f"Error al publicar comentario: {str(e)}")

    # Determinar messaging_type según ventana de 24h
    messaging_type = "RESPONSE"
    tag = None

    # Si la última interacción inbound fue hace más de ~24h, usar MESSAGE_TAG (Messenger)
    if db_engine:
        async with db_engine.connect() as conn:
            last_in = await conn.execute(
                text("""
                    SELECT created_at
                    FROM messages
                    WHERE session_id = :sid AND direction = 'in'
                    ORDER BY created_at DESC
                    LIMIT 1
                """),
                {"sid": session_id}
            )
            row = last_in.first()
            if row and row[0]:
                last_dt = row[0]
                # Asegura tz awareness
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - last_dt > timedelta(hours=23.5):
                    if platform == "fb":
                        messaging_type = "MESSAGE_TAG"
                        tag = "HUMAN_AGENT"
                    else:
                        raise HTTPException(400, "Instagram solo permite responder dentro de 24h. Pídele al usuario que envíe un nuevo mensaje.")

    # Enviar mensaje
    try:
        result = await meta_send_text(page_token, recipient_id, message, platform, messaging_type=messaging_type, tag=tag)

        # Guardar el mensaje en la base de datos
        async with db_engine.connect() as conn:
            await conn.execute(
                text("""
                    INSERT INTO messages (tenant_slug, session_id, channel, direction, author, content, payload, page_id)
                    VALUES (:tenant, :session_id, :channel, 'out', 'admin', :content, :payload, :page_id)
                """),
                {
                    "tenant": tenant_slug,
                    "session_id": session_id,
                    "channel": "instagram_dm" if platform == "ig" else "facebook_dm",
                    "content": message,
                    "payload": json.dumps({"admin_reply": True, "meta_response": result}),
                    "page_id": page_id
                }
            )
            await conn.commit()

        return {
            "ok": True,
            "message": "Mensaje enviado correctamente",
            "recipient_id": recipient_id,
            "platform": platform,
            "meta_response": result
        }
    except Exception as e:
        raise HTTPException(500, f"Error al enviar mensaje: {str(e)}")


@app.post("/v1/admin/conversations/bot-toggle")
async def admin_toggle_conversation_bot(body: ConversationBotToggle, current = Depends(require_user)):
    """Pausar o reanudar el bot para una conversación específica."""
    sid = body.session_id.strip()
    if not sid:
        raise HTTPException(400, "session_id requerido")

    sid_tenant = session_tenant_from_sid(sid)
    if not sid_tenant or sid_tenant != current["tenant_slug"]:
        raise HTTPException(403, "No tienes acceso a esta conversación")

    set_session_paused(sid, paused=not body.enabled)
    return {"ok": True, "session_id": sid, "bot_enabled": body.enabled}


@app.get("/v1/admin/conversations/bot-state")
async def admin_get_conversation_bot_state(session_id: str = Query(...), current = Depends(require_user)):
    """Devuelve el estado del bot (pausado/activo) para una conversación."""
    sid = session_id.strip()
    if not sid:
        raise HTTPException(400, "session_id requerido")
    sid_tenant = session_tenant_from_sid(sid)
    if not sid_tenant or sid_tenant != current["tenant_slug"]:
        raise HTTPException(403, "No tienes acceso a esta conversación")
    return {"ok": True, "session_id": sid, "bot_enabled": not is_session_paused(sid)}


@app.get("/v1/admin/conversations/profile")
async def admin_get_conversation_profile(
    session_id: str = Query(...),
    page_id: Optional[str] = Query(default=None),
    current = Depends(require_user)
):
    """Obtiene nombre/foto del usuario de una conversación de Messenger o Instagram."""
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    sid = session_id.strip()
    if not sid:
        raise HTTPException(400, "session_id requerido")

    tenant_slug = current["tenant_slug"]
    fb_user_id = current.get("fb_user_id")
    tenant = await fetch_tenant(tenant_slug)
    tenant_settings = (tenant.get("settings") or {}) if tenant else {}
    if not fb_user_id:
        fb_user_id = tenant_settings.get("fb_user_id")
    tenant_filter = tenant_slug

    if page_id:
        async with db_engine.connect() as conn:
            page_tenant_row = (await conn.execute(
                text("SELECT tenant_slug FROM facebook_pages WHERE page_id = :page_id"),
                {"page_id": page_id}
            )).mappings().first()
        if page_tenant_row:
            tenant_filter = page_tenant_row["tenant_slug"]

    async with db_engine.connect() as conn:
        message_row = (await conn.execute(
            text("""
                SELECT channel, direction, author, payload, page_id
                FROM messages
                WHERE tenant_slug = :tenant
                  AND session_id = :sid
                  AND channel IN ('facebook_dm', 'instagram_dm', 'facebook_comment', 'instagram_comment')
                ORDER BY CASE WHEN direction = 'in' THEN 0 ELSE 1 END, id DESC
                LIMIT 1
            """),
            {"tenant": tenant_filter, "sid": sid}
        )).mappings().first()

    if not message_row:
        raise HTTPException(404, "Conversación no encontrada")

    payload = message_row.get("payload") or {}
    if not isinstance(payload, dict):
        payload = {}
    existing_profile = payload.get("participant_profile")
    if existing_profile:
        return {"profile": existing_profile}

    parts = sid.split(":")
    if len(parts) >= 4 and parts[2] == "comment":
        participant_id = payload.get("participant_id") or payload.get("author_id") or message_row.get("author")
    else:
        participant_id = payload.get("participant_id") or (parts[2] if len(parts) >= 3 else message_row.get("author"))
    resolved_page_id = page_id or message_row.get("page_id")
    if not participant_id or not resolved_page_id:
        return {"profile": None}

    if fb_user_id:
        page_query = text("""
            SELECT page_token
            FROM facebook_pages
            WHERE page_id = :page_id
              AND (tenant_slug = :tenant OR fb_user_id = :fb_user_id)
            LIMIT 1
        """)
        page_params = {"page_id": resolved_page_id, "tenant": tenant_filter, "fb_user_id": fb_user_id}
    else:
        page_query = text("""
            SELECT page_token
            FROM facebook_pages
            WHERE page_id = :page_id
              AND tenant_slug = :tenant
            LIMIT 1
        """)
        page_params = {"page_id": resolved_page_id, "tenant": tenant_filter}

    async with db_engine.connect() as conn:
        page_row = (await conn.execute(page_query, page_params)).first()

    channel_name = message_row.get("channel")
    platform = "instagram" if channel_name in ("instagram_dm", "instagram_comment") else "facebook"
    page_token = page_row[0] if page_row else None
    profile = await fetch_meta_participant_profile(page_token, participant_id, platform)
    return {"profile": profile}


@app.get("/v1/admin/metrics/overview")
async def tenant_metrics_overview(
    days: int = Query(default=7, ge=1, le=90),
    page_id: Optional[str] = Query(default=None),
    current = Depends(require_user)
):
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    # Resolver page_id solo dentro de las páginas vinculadas al usuario autenticado.
    tenant = current["tenant_slug"]

    if page_id:
        tenant_record = await fetch_tenant(tenant)
        tenant_settings = (tenant_record.get("settings") or {}) if tenant_record else {}
        fb_user_id = current.get("fb_user_id") or tenant_settings.get("fb_user_id")
        if fb_user_id:
            page_query = text("""
                SELECT fp.tenant_slug
                FROM facebook_pages fp
                JOIN tenants t ON t.slug = fp.tenant_slug
                WHERE fp.page_id = :page_id
                  AND fp.fb_user_id = :fb_user_id
                  AND t.owner_user_id = :user_id
                LIMIT 1
            """)
            page_params = {
                "page_id": page_id,
                "fb_user_id": fb_user_id,
                "user_id": current["id"],
            }
        else:
            page_query = text("""
                SELECT tenant_slug FROM facebook_pages
                WHERE page_id = :page_id AND tenant_slug = :tenant
                LIMIT 1
            """)
            page_params = {"page_id": page_id, "tenant": tenant}
        async with db_engine.connect() as conn:
            page_data = (await conn.execute(page_query, page_params)).mappings().first()
        if not page_data:
            raise HTTPException(403, "No tienes acceso a esta página")
        tenant = page_data["tenant_slug"]

    # Construir filtros dinámicamente
    page_filter = "AND page_id = :page_id" if page_id else ""
    params = {"tenant": tenant, "days": str(days)}
    if page_id:
        params["page_id"] = page_id

    async with db_engine.connect() as conn:
        msgs = (await conn.execute(text(f"""
            SELECT
                count(*) FILTER (WHERE direction = 'in') AS inbound,
                count(*) FILTER (WHERE direction = 'out') AS outbound,
                count(DISTINCT session_id) AS conversations
            FROM messages
            WHERE tenant_slug = :tenant
              AND created_at >= NOW() - (:days || ' days')::interval
              {page_filter}
        """), params)).mappings().first() or {}

        actions = (await conn.execute(text("""
            SELECT type, count(*) AS c
            FROM events
            WHERE tenant_slug = :tenant
              AND created_at >= NOW() - (:days || ' days')::interval
              AND type IN ('lead_saved','wa_out','checkout_link_out','stripe_checkout_completed')
            GROUP BY 1
        """), {"tenant": tenant, "days": str(days)})).mappings().all()

        lead_count = (await conn.execute(text("""
            SELECT count(*) AS leads
            FROM leads
            WHERE tenant_slug = :tenant
              AND created_at >= NOW() - (:days || ' days')::interval
        """), {"tenant": tenant, "days": str(days)})).scalar_one()

        approx_tokens = (await conn.execute(text("""
            SELECT COALESCE(sum(GREATEST(char_length(content) / 4, 1)), 0)::int AS tokens
            FROM messages
            WHERE tenant_slug = :tenant
              AND direction = 'out'
              AND created_at >= NOW() - (:days || ' days')::interval
        """), {"tenant": tenant, "days": str(days)})).scalar_one()

    return {
        "messages": {
            "inbound": int(msgs.get("inbound", 0)),
            "outbound": int(msgs.get("outbound", 0)),
            "conversations": int(msgs.get("conversations", 0)),
        },
        "actions": {row["type"]: int(row["c"]) for row in actions},
        "leads": int(lead_count or 0),
        "approxTokens": int(approx_tokens or 0),
        "rangeDays": days,
    }


@app.get("/v1/admin/metrics/daily", dependencies=[Depends(require_admin)])
async def admin_metrics_daily(tenant: str = Query(default="")):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    if not db_engine:
        raise HTTPException(503, "Database not configured")
    q1 = """
        SELECT date_trunc('day', created_at) AS day, count(*)::int AS leads
        FROM leads
        WHERE (:tenant = '' OR tenant_slug = :tenant)
        GROUP BY 1 ORDER BY 1 DESC LIMIT 30
    """
    q2 = """
        SELECT date_trunc('day', created_at) AS day, 
               sum(CASE WHEN type='opened' THEN 1 ELSE 0 END)::int AS opened,
               sum(CASE WHEN type='first_interaction' THEN 1 ELSE 0 END)::int AS first_interaction,
               sum(CASE WHEN type='message_sent' THEN 1 ELSE 0 END)::int AS message_sent,
               sum(CASE WHEN type='wa_click' THEN 1 ELSE 0 END)::int AS wa_click
        FROM events
        WHERE (:tenant = '' OR tenant_slug = :tenant)
        GROUP BY 1 ORDER BY 1 DESC LIMIT 30
    """
    async with db_engine.connect() as conn:
        leads = (await conn.execute(text(q1), {"tenant": tenant})).mappings().all()
        evs   = (await conn.execute(text(q2), {"tenant": tenant})).mappings().all()
    return {"leads": list(leads), "events": list(evs)}

@app.get("/v1/admin/export/leads.csv", dependencies=[Depends(require_admin)])
async def export_leads_csv(tenant: str = Query(default="")):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    if not db_engine:
        raise HTTPException(503, "Database not configured")
    q = """
      SELECT id, tenant_slug, session_id, name, method, contact,
             COALESCE(meta->>'preferred_slot','') AS preferred_slot,
             created_at
      FROM leads
      WHERE (:tenant = '' OR tenant_slug = :tenant)
      ORDER BY created_at DESC
    """
    async with db_engine.connect() as conn:
        rows = (await conn.execute(text(q), {"tenant": tenant})).mappings().all()
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=["id","tenant_slug","session_id","name","method","contact","preferred_slot","created_at"])
    writer.writeheader()
    for r in rows:
        writer.writerow(dict(r))
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=leads.csv"})

@app.get("/v1/admin/export/events.csv", dependencies=[Depends(require_admin)])
async def export_events_csv(tenant: str = Query(default=""), days: int = 30):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    if not db_engine:
        raise HTTPException(503, "Database not configured")
    q = """
      SELECT id, tenant_slug, session_id, type, payload, created_at
      FROM events
      WHERE (:tenant = '' OR tenant_slug = :tenant)
        AND created_at >= now() - (:days || ' days')::interval
      ORDER BY created_at DESC
    """
    async with db_engine.connect() as conn:
        rows = (await conn.execute(text(q), {"tenant": tenant, "days": days})).mappings().all()
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=["id","tenant_slug","session_id","type","payload","created_at"])
    writer.writeheader()
    for r in rows:
        row = dict(r)
        row["payload"] = json.dumps(row.get("payload") or {})
        writer.writerow(row)
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=events.csv"})

@app.get("/v1/admin/meta/diagnostics", dependencies=[Depends(require_admin)])
async def admin_meta_diagnostics(tenant: str = Query(default="")):
    """Diagnóstico de configuración Meta por tenant (DB-only), con máscaras.

    Responde si el tenant existe y si tiene presentes:
    - settings.fb_page_id
    - settings.fb_page_token
    - settings.ig_user_id
    Además, muestra máscaras y checks básicos.
    """
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    t = await fetch_tenant(tenant)
    if not t:
        raise HTTPException(404, f"Tenant '{tenant}' no encontrado")

    s = (t or {}).get("settings", {}) or {}
    fb_page_id = str(s.get("fb_page_id", "") or "")
    fb_page_token = str(s.get("fb_page_token", "") or "")
    ig_user_id = str(s.get("ig_user_id", "") or "")

    warnings: list[str] = []
    if not fb_page_token:
        warnings.append("Falta settings.fb_page_token en DB: no se pueden enviar respuestas")
    if not fb_page_id:
        warnings.append("Falta settings.fb_page_id en DB: private replies podrían fallar")
    if not ig_user_id:
        warnings.append("Falta settings.ig_user_id en DB: IG comments/DM podrían no mapear tenant")

    return {
        "ok": True,
        "tenant": tenant,
        "settings": {
            "fb_page_id_present": bool(fb_page_id),
            "fb_page_token_present": bool(fb_page_token),
            "ig_user_id_present": bool(ig_user_id),
            "fb_page_id_masked": _mask(fb_page_id, 4),
            "fb_page_token_masked": _mask(fb_page_token, 6),
            "ig_user_id_masked": _mask(ig_user_id, 4),
        },
        "capabilities": {
            "can_reply_dms": bool(fb_page_token),
            "can_reply_comments_fb": bool(fb_page_token),
            "can_reply_comments_ig": bool(fb_page_token),
        },
        "webhook": {
            "verify_token_present": bool(os.getenv("META_VERIFY_TOKEN", "")),
        },
        "warnings": warnings,
    }

@app.post("/v1/admin/meta/test-reply", dependencies=[Depends(require_admin)])
async def admin_meta_test_reply(body: MetaTestReplyIn):
    # Validar tenant
    tenant_slug = (body.tenant or "").strip()
    if tenant_slug and not valid_slug(tenant_slug):
        raise HTTPException(400, "Invalid tenant")
    t = await fetch_tenant(tenant_slug)
    if not t:
        raise HTTPException(404, f"Tenant '{tenant_slug}' no encontrado")

    # Obtener página activa (multi-tenant)
    active_page = await get_active_facebook_page(tenant_slug)
    if active_page:
        page_id = active_page["page_id"]
        page_token = active_page["page_token"]
        ig_user_id = active_page["ig_user_id"] or ""
    else:
        # Fallback: leer desde settings (modelo antiguo)
        page_id, page_token, ig_user_id = fb_tokens_from_tenant(t)

    if not page_token:
        raise HTTPException(400, "Falta page_token para el tenant (no hay página activa)")

    platform = (body.platform or "").strip().lower()
    comment_id = (body.commentId or "").strip()
    if not comment_id:
        raise HTTPException(400, "Falta commentId")

    message_public = body.text or "Prueba: respuesta pública desde backend (test)."
    message_private = body.text or "Prueba: mensaje privado desde backend (test)."
    mode = (body.mode or "both").strip().lower()

    results = {"public": None, "private": None}

    # Ejecutar reply público
    if mode in {"public", "both"}:
        try:
            if platform in {"facebook", "page", "fb"}:
                data = await fb_reply_comment(page_token, comment_id, message_public)
            elif platform in {"instagram", "ig"}:
                data = await ig_reply_comment(page_token, comment_id, message_public)
            else:
                raise HTTPException(400, "platform debe ser 'facebook'|'page'|'fb' o 'instagram'|'ig'")
            results["public"] = {"ok": True, "data": data}
        except Exception as e:
            results["public"] = {"ok": False, "error": str(e)}

    # Ejecutar reply privado (FB: private reply via Page Messages). IG puede fallar; se reporta el error.
    if mode in {"private", "both"}:
        try:
            if platform in {"facebook", "page", "fb"}:
                data = await meta_private_reply_to_comment(page_id, page_token, comment_id, message_private)
            elif platform in {"instagram", "ig"}:
                # Para IG, este método puede no estar soportado; intentamos y reportamos
                data = await meta_private_reply_to_comment(page_id, page_token, comment_id, message_private)
            else:
                raise HTTPException(400, "platform debe ser 'facebook'|'page'|'fb' o 'instagram'|'ig'")
            results["private"] = {"ok": True, "data": data}
        except Exception as e:
            results["private"] = {"ok": False, "error": str(e)}

    return {
        "ok": True,
        "tenant": tenant_slug,
        "platform": platform,
        "commentId": comment_id,
        "results": results,
    }

@app.post("/v1/admin/run-migrations", dependencies=[Depends(require_admin)])
async def admin_run_migrations():
    """Ejecuta todas las migraciones pendientes en la base de datos."""
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    MIGRATIONS = [
        "migrations/002_add_fb_user_id.sql",
        "migrations/003_add_page_settings.sql",
        "migrations/004_add_page_id_to_messages.sql",
    ]

    results = []

    for migration_file in MIGRATIONS:
        migration_result = {
            "file": migration_file,
            "statements": [],
            "success": False
        }

        try:
            # Leer el archivo de migración
            if not os.path.exists(migration_file):
                migration_result["error"] = f"Archivo no encontrado: {migration_file}"
                results.append(migration_result)
                continue

            with open(migration_file, 'r', encoding='utf-8') as f:
                sql = f.read()

            async with db_engine.begin() as conn:
                # Separar y ejecutar cada statement
                lines = sql.split('\n')
                current_statement = []

                for line in lines:
                    # Saltar comentarios y líneas vacías
                    stripped = line.strip()
                    if not stripped or stripped.startswith('--'):
                        continue

                    current_statement.append(line)

                    # Si encuentra un punto y coma, ejecutar el statement
                    if ';' in line:
                        stmt = '\n'.join(current_statement).strip()
                        if stmt and not stmt.startswith('--'):
                            try:
                                await conn.execute(text(stmt))
                                migration_result["statements"].append({
                                    "sql": stmt[:100] + "..." if len(stmt) > 100 else stmt,
                                    "status": "OK"
                                })
                            except Exception as e:
                                error_msg = str(e)
                                # Ignorar errores de "ya existe"
                                if "already exists" in error_msg or "duplicate" in error_msg.lower():
                                    migration_result["statements"].append({
                                        "sql": stmt[:100] + "..." if len(stmt) > 100 else stmt,
                                        "status": "SKIPPED (already exists)"
                                    })
                                else:
                                    migration_result["statements"].append({
                                        "sql": stmt[:100] + "..." if len(stmt) > 100 else stmt,
                                        "status": "ERROR",
                                        "error": error_msg[:200]
                                    })
                                    raise
                        current_statement = []

            migration_result["success"] = True

        except Exception as e:
            migration_result["error"] = str(e)[:500]

        results.append(migration_result)

    all_success = all(r["success"] for r in results)

    return {
        "ok": all_success,
        "message": "Todas las migraciones completadas" if all_success else "Algunas migraciones fallaron",
        "migrations": results
    }

async def get_available_slots(t: Optional[dict], days_ahead: int = 5, slot_duration_min: int = 60, max_slots: int = 6) -> list[dict]:
    """
    Consulta Google Calendar freebusy y devuelve hasta max_slots horarios libres
    en los próximos days_ahead días hábiles, dentro del horario laboral del tenant.
    """
    cfg = calendar_cfg_from_tenant(t)
    await cleanup_expired_google_appointment_holds(t)
    calendar_id = cfg.get("calendar_id")
    if not calendar_id:
        return []

    try:
        access_token = await get_google_access_token_for_tenant(t)
    except Exception:
        return []

    tz_name = cfg.get("timezone") or GOOGLE_CALENDAR_DEFAULT_TZ
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("America/Mexico_City")

    # Horario laboral configurable desde settings del tenant
    settings = (t or {}).get("settings", {}) or {}
    work_start_h = int(settings.get("booking_work_start_hour", 9))
    work_end_h   = int(settings.get("booking_work_end_hour", 18))

    now_local = datetime.now(tz)
    slots: list[dict] = []
    day = now_local.date()
    days_checked = 0

    while len(slots) < max_slots and days_checked < days_ahead + 7:
        days_checked += 1
        day = day + timedelta(days=1)
        # Saltar fines de semana
        if day.weekday() >= 5:
            continue

        day_start = datetime(day.year, day.month, day.day, work_start_h, 0, tzinfo=tz)
        day_end   = datetime(day.year, day.month, day.day, work_end_h,   0, tzinfo=tz)

        # Consultar freebusy para este día
        try:
            async with httpx.AsyncClient(timeout=10) as hc:
                resp = await hc.post(
                    "https://www.googleapis.com/calendar/v3/freeBusy",
                    headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
                    json={
                        "timeMin": day_start.isoformat(),
                        "timeMax": day_end.isoformat(),
                        "items": [{"id": calendar_id}],
                    },
                )
            if resp.status_code != 200:
                continue
            busy_periods = resp.json().get("calendars", {}).get(calendar_id, {}).get("busy", [])
        except Exception:
            continue

        # Generar slots libres
        cursor = day_start
        while cursor + timedelta(minutes=slot_duration_min) <= day_end and len(slots) < max_slots:
            slot_end = cursor + timedelta(minutes=slot_duration_min)
            overlap = any(
                cursor < datetime.fromisoformat(b["end"]).astimezone(tz) and
                slot_end > datetime.fromisoformat(b["start"]).astimezone(tz)
                for b in busy_periods
            )
            if not overlap:
                slots.append({
                    "start": cursor.isoformat(),
                    "end": slot_end.isoformat(),
                    "label": cursor.strftime("%-d %b, %H:%M"),
                    "date": cursor.strftime("%Y-%m-%d"),
                    "time": cursor.strftime("%H:%M"),
                })
            cursor = slot_end

    return slots


async def begin_product_appointment(sid: str, t: Optional[dict], item: dict) -> str:
    if not google_calendar_ready_for_tenant(t):
        return "Este servicio requiere Google Calendar. El negocio todavía no lo tiene conectado y configurado."
    if not _tenant_stripe_acct(t):
        return "Este servicio requiere pago en línea, pero Stripe todavía no está conectado para este negocio."
    appointment = item.get("appointment") or {}
    try:
        duration = int(appointment.get("duration_minutes") or 30)
    except (TypeError, ValueError):
        duration = 30
    slots = await get_available_slots(t, slot_duration_min=duration)
    if not slots:
        return "No encontré horarios disponibles para esta cita. Intenta más tarde o contacta al negocio."
    fields = appointment.get("collect_fields") or ["name", "email"]
    fields = ["name"] + [field for field in fields if field != "name"]
    flow = get_flow(sid)
    flow.update({
        "stage": "appointment_pick_slot",
        "appointment_product": item,
        "appointment_fields": fields,
        "appointment_index": 0,
        "available_slots": slots,
        "booking_answers": {},
    })
    lines = [f"Para agendar *{item.get('name') or 'esta cita'}* ({appointment.get('type') or 'Cita'}), elige un horario:"]
    lines.extend(f"{index}. {slot['label']}" for index, slot in enumerate(slots, 1))
    lines.append("Responde con el número de horario. Lo apartaremos durante 10 minutos mientras realizas el pago.")
    return "\n".join(lines)


async def continue_product_appointment(sid: str, message: str, t: Optional[dict]) -> dict:
    flow = get_flow(sid)
    if flow.get("stage") == "appointment_choose_product":
        products = flow.get("appointment_products") or []
        try:
            index = int((message or "").strip()) - 1
            product = products[index]
        except (ValueError, IndexError):
            return {"content": "Responde con el número de uno de los servicios de cita que te mostré."}
        flow["stage"] = None
        return {"content": await begin_product_appointment(sid, t, product)}
    product = flow.get("appointment_product") or {}
    appointment = product.get("appointment") or {}
    if flow.get("stage") == "appointment_pick_slot":
        slots = flow.get("available_slots") or []
        try:
            index = int((message or "").strip()) - 1
            chosen = slots[index]
        except (ValueError, IndexError):
            return {"content": "Responde con el número de uno de los horarios que te mostré."}
        answers = flow.setdefault("booking_answers", {})
        answers.update({"date": chosen["date"], "time": chosen["time"]})
        flow["stage"] = "appointment_collect"
        flow["appointment_index"] = 0
        field = (flow.get("appointment_fields") or ["name"])[0]
        return {"content": f"Elegiste *{chosen['label']}*. {booking_question_for_field(field)}"}

    fields = flow.get("appointment_fields") or ["name"]
    index = int(flow.get("appointment_index") or 0)
    field = fields[index]
    valid, normalized, error = validate_booking_field_value(field, message or "")
    if not valid:
        return {"content": f"{error}\n{booking_question_for_field(field)}"}
    answers = flow.setdefault("booking_answers", {})
    answers[field] = normalized
    index += 1
    flow["appointment_index"] = index
    if index < len(fields):
        return {"content": booking_question_for_field(fields[index])}

    answers["appointment_type"] = appointment.get("type") or product.get("name") or "Cita"
    answers["duration_minutes"] = appointment.get("duration_minutes") or 30
    answers["collected_fields"] = fields
    hold = None
    try:
        hold = await create_google_calendar_event(t, sid, answers, tentative=True)
        session = await _create_checkout_for_item(t, product, qty=1, mode="payment", appointment_hold_event_id=hold.get("id") or "")
        reset_contact_flow(sid)
        return {
            "content": f"Ya aparté el horario durante 10 minutos. Completa el pago de {product.get('name') or 'la cita'} para confirmar tu cita.",
            "checkout_url": session.get("url"),
            "label": "Pagar y confirmar cita",
        }
    except Exception as error:
        if hold and hold.get("id"):
            await update_google_calendar_event(t, hold["id"], delete=True)
        reset_contact_flow(sid)
        log.warning("Could not start paid appointment checkout: %s", error)
        return {"content": "No pude iniciar el pago de esta cita. No se cobró nada; intenta nuevamente."}


async def handle_booking_flow_wa(sid: str, message: str, t: Optional[dict], tenant_slug: str) -> Optional[str]:
    """
    Maneja el flujo de citas para WhatsApp.
    Retorna el texto de respuesta si hay flujo activo, o None para continuar con el LLM.
    """
    booking_cfg = calendar_cfg_from_tenant(t)
    flow = get_flow(sid)
    text_lc = (message or "").lower()

    if flow.get("stage") and any(k in text_lc for k in ["cancelar", "cancel", "salir", "reiniciar", "otro tema"]):
        reset_contact_flow(sid)
        return "Entendido, cancelé el proceso. ¿En qué más te ayudo?"

    if str(flow.get("stage") or "").startswith("appointment_"):
        result = await continue_product_appointment(sid, message, t)
        return result["content"] + (f"\n\nPagar y confirmar: {result['checkout_url']}" if result.get("checkout_url") else "")

    if flow.get("stage") is None and (wants_booking(message) or any(word in text_lc for word in ["comprar", "pagar", "checkout"])):
        appointment_items = [item for item in await fetch_catalog_for_tenant(t) if (item.get("appointment") or {}).get("enabled")]
        match = _match_catalog_item(text_lc, appointment_items) if appointment_items else None
        if not match and len(appointment_items) == 1:
            match = appointment_items[0]
        if match:
            return await begin_product_appointment(sid, t, match)
        if len(appointment_items) > 1 and wants_booking(message):
            flow["stage"] = "appointment_choose_product"
            flow["appointment_products"] = appointment_items
            lines = ["¿Qué tipo de cita quieres agendar?"]
            lines.extend(f"{index}. {item.get('name')} — {(item.get('appointment') or {}).get('type') or 'Cita'}" for index, item in enumerate(appointment_items[:8], 1))
            return "\n".join(lines)

    # Reset si el usuario quiere salir del flujo
    if flow.get("stage") and any(k in text_lc for k in ["cancelar", "cancel", "salir", "reiniciar", "otro tema"]):
        reset_contact_flow(sid)
        return "Entendido, cancelé el proceso de agendado. ¿En qué más te puedo ayudar?"

    # Iniciar flujo de citas
    if flow["stage"] is None and wants_booking(message):
        if not google_calendar_ready_for_tenant(t):
            return "Me encantaría agendarte, pero el calendario aún no está configurado. Puedes escribirnos directamente por WhatsApp o correo para coordinar."

        # Obtener slots disponibles
        slots = await get_available_slots(t)
        if slots:
            flow["stage"] = "pick_slot"
            flow["available_slots"] = slots
            flow["booking_answers"] = {}
            lines = ["Perfecto, aquí tienes los horarios disponibles:\n"]
            for i, s in enumerate(slots, 1):
                lines.append(f"{i}. {s['label']}")
            lines.append("\nResponde con el número de tu preferencia.")
            return "\n".join(lines)
        else:
            # Sin slots o sin Google Calendar → flujo manual
            flow["stage"] = "booking_collect"
            flow["booking_fields"] = booking_cfg["collect_fields"]
            flow["booking_answers"] = {}
            flow["booking_index"] = 0
            first_field = flow["booking_fields"][0]
            return f"Perfecto, vamos a agendar tu cita. {booking_question_for_field(first_field)}"

    # Usuario eligió un slot
    if flow["stage"] == "pick_slot":
        slots = flow.get("available_slots", [])
        try:
            choice = int(message.strip()) - 1
            assert 0 <= choice < len(slots)
            chosen = slots[choice]
        except (ValueError, AssertionError):
            lines = ["Por favor responde con un número de la lista:\n"]
            for i, s in enumerate(slots, 1):
                lines.append(f"{i}. {s['label']}")
            return "\n".join(lines)

        flow["booking_answers"]["date"] = chosen["date"]
        flow["booking_answers"]["time"] = chosen["time"]
        # Remover date/time de los campos a recolectar si ya los tenemos
        fields = [f for f in booking_cfg["collect_fields"] if f not in ("date", "time")]
        if fields:
            flow["stage"] = "booking_collect"
            flow["booking_fields"] = fields
            flow["booking_index"] = 0
            return f"Perfecto, el *{chosen['label']}*. {booking_question_for_field(fields[0])}"
        else:
            # Solo necesitaban fecha/hora, crear evento directo
            flow["stage"] = "booking_collect"
            flow["booking_fields"] = []
            flow["booking_index"] = 0
            return f"Perfecto, reservado el *{chosen['label']}*. ¿Cuál es tu nombre completo?"

    # Recopilar datos del flujo
    if flow["stage"] == "booking_collect":
        fields = flow.get("booking_fields") or booking_cfg["collect_fields"]
        idx = int(flow.get("booking_index") or 0)
        if idx < 0 or idx >= len(fields):
            idx = 0
        current_field = fields[idx]
        ok, normalized, error_msg = validate_booking_field_value(current_field, message or "")
        if not ok:
            return f"{error_msg}\n{booking_question_for_field(current_field)}"

        answers = flow.setdefault("booking_answers", {})
        answers[current_field] = normalized
        if current_field == "name" and not flow.get("name"):
            flow["name"] = normalized.title()
        if current_field in {"email", "whatsapp", "phone"} and not flow.get("method"):
            flow["method"] = "email" if current_field == "email" else "whatsapp"
            flow["contact"] = normalized

        next_idx = idx + 1
        flow["booking_index"] = next_idx

        # Aún quedan campos
        if next_idx < len(fields):
            return booking_question_for_field(fields[next_idx])

        # Todos los datos recopilados — crear evento
        try:
            event_data = await create_google_calendar_event(t, sid, answers)
            lead_contact = answers.get("email") or answers.get("whatsapp") or answers.get("phone") or "n/a"
            lead_method = "email" if answers.get("email") else "whatsapp" if answers.get("whatsapp") else "llamada"
            await save_lead(tenant_slug, sid, answers.get("name") or "Prospecto", lead_method, str(lead_contact),
                            meta={"source": "whatsapp", "booking": answers, "calendar_event_id": event_data.get("id")})
            confirm = f"✅ ¡Listo! Tu cita quedó agendada para el {answers.get('date')} a las {answers.get('time')}."
            if event_data.get("html_link"):
                confirm += f"\n📅 Ver en Google Calendar: {event_data['html_link']}"
            if event_data.get("hangout_link"):
                confirm += f"\n🎥 Meet: {event_data['hangout_link']}"
        except Exception as e:
            log.warning(f"WA booking calendar error: {e}")
            confirm = "Ya tengo tus datos. No pude crear el evento automáticamente, pero te contactamos para confirmar el horario. ✅"

        reset_contact_flow(sid)
        return confirm

    return None


@app.post("/v1/twilio/whatsapp/webhook")
async def twilio_whatsapp_webhook(request: Request, tenant: str = Query(default="")):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")

    form = await request.form()
    # Guardar body para validación de firma
    request.state._twilio_body = {k: str(v) for k, v in form.items()}

    t = await fetch_tenant(tenant)
    _, auth_token_for_signature, _, _ = twilio_cfg_from_tenant(t)
    auth_token_for_signature = auth_token_for_signature or TWILIO_AUTH_TOKEN
    if not _twilio_req_is_valid(request, auth_token_for_signature):
        raise HTTPException(403, "Invalid Twilio signature")

    from_raw = str(form.get("From", ""))
    body_txt = str(form.get("Body", "")).strip()
    if not from_raw or not body_txt:
        return Response("<Response></Response>", media_type="application/xml")
    
    text_lc = body_txt.lower()
    phone = norm_phone(from_raw)
    sid_session = f"wa:{phone}"
    sid = ensure_session(sid_session)
    add_message(sid, "user", body_txt)
    asyncio.create_task(store_event(tenant or "public", sid, "wa_in", {"from": from_raw, "text": body_txt}))
    asyncio.create_task(log_message(tenant or "public", sid, "whatsapp", "in", body_txt, author=from_raw))

    ml_approval_reply = await handle_mercadolibre_approval_command(tenant or "public", from_raw, body_txt)
    if ml_approval_reply:
        add_message(sid, "assistant", ml_approval_reply)
        asyncio.create_task(log_message(tenant or "public", sid, "whatsapp", "out", ml_approval_reply, author="bot"))
        twiml = MessagingResponse()
        twiml.message(ml_approval_reply)
        return Response(str(twiml), media_type="application/xml")

    if t and not tenant_bot_enabled(t):
        off_msg = ((t.get("settings") or {}).get("bot_off_message") or "El asistente está en pausa. Escríbenos directamente por WhatsApp al enlace habitual.")
        add_message(sid, "assistant", off_msg)
        asyncio.create_task(store_event(tenant or "public", sid, "wa_out", {"to": from_raw, "text": off_msg[:MAX_TEXT_LENGTH]}))
        asyncio.create_task(log_message(tenant or "public", sid, "whatsapp", "out", off_msg, author="bot"))
        twiml = MessagingResponse()
        twiml.message(off_msg)
        return Response(str(twiml), media_type="application/xml")

    # Fast-path: "quiero suscribirme al plan starter/meta"
    if any(k in text_lc for k in ["compr", "compra", "pagar", "pago", "checkout", "suscrib"]) and ("starter" in text_lc or "meta" in text_lc):
        plan = "starter" if "starter" in text_lc else "meta"
        try:
            prices = _tenant_stripe_prices(t)
            if plan not in prices:
                prices = await ensure_prices_for_tenant(t)
            price_id = prices[plan]
            session = await _create_checkout_for_any(t, price_id=price_id, qty=1, mode="subscription")
            answer = f"Listo ✅ Aquí tienes tu enlace de suscripción al plan {plan.title()}: {session['url']}"
            add_message(sid, "assistant", answer)
            asyncio.create_task(store_event(tenant or "public", sid, "wa_out", {"to": from_raw, "text": answer[:MAX_TEXT_LENGTH]}))
            asyncio.create_task(log_message(tenant or "public", sid, "whatsapp", "out", answer, author="bot"))
            twiml = MessagingResponse()
            twiml.message(answer)
            return Response(str(twiml), media_type="application/xml")
        except Exception as e:
            log.warning(f"WA fast-path checkout falló: {e}")
            # si falla, sigue al comportamiento normal con LLM


    # Flujo de citas (tiene prioridad sobre el LLM)
    booking_reply = await handle_booking_flow_wa(sid, body_txt, t, tenant or "public")
    if booking_reply is not None:
        add_message(sid, "assistant", booking_reply)
        asyncio.create_task(log_message(tenant or "public", sid, "whatsapp", "out", booking_reply, author="bot"))
        twiml = MessagingResponse()
        twiml.message(booking_reply)
        return Response(str(twiml), media_type="application/xml")

    catalog_items = await fetch_catalog_for_tenant(t)
    catalog_summary = summarize_catalog_for_prompt(catalog_items)
    system_prompt = build_system_for_tenant(t)
    if catalog_summary:
        system_prompt = f"{system_prompt}\n\n{catalog_summary}"
    messages = build_messages_with_history(sid, system_prompt)
    answer = await generate_answer(messages, tenant)

    # Si el bot mencionó algún producto del catálogo, adjuntar detalles como texto
    if catalog_items:
        answer_lc = answer.lower()
        top_products = _find_top_products(f"{body_txt} {answer}", catalog_items, top_n=2)
        mentioned = [p for p in top_products if (p.get("name") or "").lower() in answer_lc]
        if mentioned:
            # Quitar sugerencias de demo/cotización cuando hay producto concreto
            import re as _re
            answer = _re.sub(
                r"[.!]?\s*(también\s+puedo\s+ayudarte\s+a\s+(cotizarlo|agendar\s+una?\s+demo)[^.!?]*[.!?]?)",
                "",
                answer,
                flags=_re.IGNORECASE
            ).strip()

            extra_lines = []
            for p in mentioned:
                raw = p.get("raw") or {}
                variants = (raw.get("variants") or [])[:3]
                store_url = (p.get("url") or "").rsplit("/products/", 1)[0]

                line = f"\n\n*{p.get('name', '')}*"
                if p.get("url"):
                    line += f"\n🛍 Ver producto: {p['url']}"

                if len(variants) > 1:
                    # Mostrar hasta 3 presentaciones con precio y carrito
                    for v in variants:
                        v_title = v.get("title", "")
                        v_price_raw = v.get("price", "")
                        try:
                            v_price = f"${float(v_price_raw):,.2f} MXN" if v_price_raw else ""
                        except (ValueError, TypeError):
                            v_price = v_price_raw
                        v_id = v.get("id")
                        cart_url = f"{store_url}/cart/{v_id}:1" if v_id and store_url else None
                        line += f"\n\n• *{v_title}* — {v_price}"
                        if cart_url:
                            line += f"\n  🛒 {cart_url}"
                else:
                    # Producto de una sola presentación
                    variant_id = (variants[0] if variants else {}).get("id")
                    cart_url = f"{store_url}/cart/{variant_id}:1" if variant_id and store_url else None
                    if p.get("price_display"):
                        line += f"\nPrecio: {p['price_display']}"
                    if cart_url:
                        line += f"\n🛒 Agregar al carrito: {cart_url}"

                extra_lines.append(line)
            answer += "".join(extra_lines)

            # Imagen del primer producto mencionado
            product_image_url = mentioned[0].get("image") if mentioned else None
        else:
            product_image_url = None
    else:
        product_image_url = None

    add_message(sid, "assistant", answer)
    asyncio.create_task(store_event(tenant or "public", sid, "wa_out", {"to": from_raw, "text": answer[:MAX_TEXT_LENGTH]}))
    asyncio.create_task(log_message(tenant or "public", sid, "whatsapp", "out", answer, author="bot"))

    twiml = MessagingResponse()
    msg = twiml.message(answer)
    if product_image_url:
        msg.media(product_image_url)
    return Response(str(twiml), media_type="application/xml")

@app.options("/v1/admin/export/leads.csv")
async def options_export_leads():
    return Response(status_code=204)

@app.options("/v1/admin/export/events.csv")
async def options_export_events():
    return Response(status_code=204)

#----------Integracion Stripe --------------
#Endpoint para generar link de onboarding
@app.post("/v1/admin/stripe/connect/onboard", dependencies=[Depends(require_admin)])
async def stripe_connect_onboard(tenant: str = Query(...)):
    t = await fetch_tenant(tenant)
    if not t:
        raise HTTPException(404, "Tenant no encontrado")

    acct = _tenant_stripe_acct(t)
    if not acct:
        account = stripe.Account.create(
            type="express",
            country="MX",
            capabilities={
                "card_payments": {"requested": True},
                "transfers": {"requested": True},
            },
        )
        acct = account.id
        await merge_tenant_settings(tenant, {"stripe_acct": acct})

    link = stripe.AccountLink.create(
        account=acct,
        refresh_url=f"{SITE_URL}/connect/refresh?tenant={tenant}",
        return_url=f"{SITE_URL}/connect/return?tenant={tenant}",
        type="account_onboarding",
    )
    return {"onboarding_url": link.url, "acct": acct}

#----------Stripe per Tenant (Multi-brand) --------------
@app.get("/v1/admin/stripe/onboard")
async def stripe_onboard_tenant(tenant_slug: str = Query(...), token: str = Query(None)):
    """
    Inicia el onboarding de Stripe para un tenant/marca específico.
    Acepta token como query parameter para permitir redirecciones desde el navegador.
    """
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    # Validar token manualmente desde query parameter
    if not token:
        raise HTTPException(status_code=401, detail="Missing token parameter")

    try:
        payload = decode_access_token(token)
        user = await fetch_user_by_id(int(payload.get("sub", 0)))
        if not user or user.get("tenant_slug") != payload.get("tenant"):
            raise HTTPException(status_code=401, detail="Invalid credentials")
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"Invalid token: {str(e)}")

    async with db_engine.connect() as conn:
        # Obtener el tenant
        result = await conn.execute(
            text("SELECT slug, name, stripe_acct, owner_user_id FROM tenants WHERE slug = :slug"),
            {"slug": tenant_slug}
        )
        tenant = result.mappings().first()

        if not tenant:
            raise HTTPException(404, "Tenant no encontrado")

        # Verificar que el usuario sea el dueño
        if tenant["owner_user_id"] != user["id"]:
            raise HTTPException(403, "No tienes permiso para modificar este tenant")

        # Verificar si ya tiene una cuenta de Stripe
        acct = tenant["stripe_acct"]
        if not acct:
            # Crear nueva cuenta de Stripe
            account = stripe.Account.create(
                type="express",
                country="MX",
                capabilities={
                    "card_payments": {"requested": True},
                    "transfers": {"requested": True},
                },
            )
            acct = account.id

            # Guardar en la base de datos
            async with db_engine.begin() as conn_write:
                await conn_write.execute(
                    text("UPDATE tenants SET stripe_acct = :acct WHERE slug = :slug"),
                    {"acct": acct, "slug": tenant_slug}
                )

        # Crear link de onboarding
        link = stripe.AccountLink.create(
            account=acct,
            refresh_url=f"{SITE_URL}/dashboard?tab=integrations&stripe_refresh=true&tenant={tenant_slug}",
            return_url=f"{SITE_URL}/dashboard?tab=integrations&stripe_connected=true&tenant={tenant_slug}",
            type="account_onboarding",
        )

        # Redirigir al usuario al onboarding de Stripe
        from fastapi.responses import RedirectResponse
        return RedirectResponse(url=link.url)


@app.get("/v1/admin/stripe/dashboard")
async def stripe_dashboard_tenant(tenant_slug: str = Query(...), token: str = Query(None)):
    """
    Genera un link al dashboard de Stripe para un tenant/marca específico.
    Acepta token como query parameter para permitir redirecciones desde el navegador.
    """
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    # Validar token manualmente desde query parameter
    if not token:
        raise HTTPException(status_code=401, detail="Missing token parameter")

    try:
        payload = decode_access_token(token)
        user = await fetch_user_by_id(int(payload.get("sub", 0)))
        if not user or user.get("tenant_slug") != payload.get("tenant"):
            raise HTTPException(status_code=401, detail="Invalid credentials")
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"Invalid token: {str(e)}")

    async with db_engine.connect() as conn:
        # Obtener el tenant
        result = await conn.execute(
            text("SELECT stripe_acct, owner_user_id FROM tenants WHERE slug = :slug"),
            {"slug": tenant_slug}
        )
        tenant = result.mappings().first()

        if not tenant:
            raise HTTPException(404, "Tenant no encontrado")

        # Verificar que el usuario sea el dueño
        if tenant["owner_user_id"] != user["id"]:
            raise HTTPException(403, "No tienes permiso para acceder a este tenant")

        if not tenant["stripe_acct"]:
            raise HTTPException(404, "Stripe no conectado para este tenant")

        # Crear login link para el dashboard
        login_link = stripe.Account.create_login_link(tenant["stripe_acct"])

        # Redirigir al dashboard de Stripe
        from fastapi.responses import RedirectResponse
        return RedirectResponse(url=login_link.url)

#----------WhatsApp Activation Request --------------
@app.post("/v1/admin/whatsapp/request-activation")
async def whatsapp_request_activation(body: dict, current = Depends(require_user)):
    """
    Recibe una solicitud de activación de WhatsApp del cliente y envía un correo al equipo.
    Body: { business_name, phone_number, contact_email, additional_info }
    """
    tenant_slug = current["tenant_slug"]
    user_email = current.get("email", "unknown")

    business_name = body.get("business_name", "").strip()
    phone_number = body.get("phone_number", "").strip()
    contact_email = body.get("contact_email", "").strip()
    additional_info = body.get("additional_info", "").strip()

    if not business_name or not phone_number or not contact_email:
        raise HTTPException(400, "business_name, phone_number y contact_email son requeridos")

    # Enviar correo al equipo de Acidia
    import resend

    resend_api_key = os.getenv("RESEND_API_KEY")
    if not resend_api_key:
        print("⚠️ RESEND_API_KEY no configurado, no se puede enviar correo de solicitud")
        raise HTTPException(500, "Servicio de correo no configurado")

    resend.api_key = resend_api_key

    # Email para el equipo
    email_body = f"""
    <h2>Nueva Solicitud de Activación de WhatsApp</h2>

    <h3>Información del Cliente:</h3>
    <ul>
        <li><strong>Tenant:</strong> {tenant_slug}</li>
        <li><strong>Email de Usuario:</strong> {user_email}</li>
        <li><strong>Nombre del Negocio:</strong> {business_name}</li>
        <li><strong>Número de Teléfono:</strong> {phone_number}</li>
        <li><strong>Email de Contacto:</strong> {contact_email}</li>
    </ul>

    {f'<h3>Información Adicional:</h3><p>{additional_info}</p>' if additional_info else ''}

    <hr>
    <p><small>Esta solicitud fue enviada desde el dashboard de Acidia.</small></p>
    """

    try:
        resend.Emails.send({
            "from": "Acidia Platform <noreply@acidia.app>",
            "to": ["info@acidia.app"],
            "subject": f"Nueva Solicitud WhatsApp - {business_name}",
            "html": email_body
        })
        print(f"✅ Solicitud de WhatsApp enviada para tenant {tenant_slug}")
    except Exception as e:
        print(f"❌ Error enviando correo de solicitud WhatsApp: {e}")
        raise HTTPException(500, "Error al enviar solicitud")

    return {"success": True, "message": "Solicitud enviada correctamente"}

#----------WhatsApp Cloud API / Embedded Signup --------------
@app.get("/v1/admin/whatsapp/cloud/config")
async def whatsapp_cloud_config(current = Depends(require_user)):
    tenant = await fetch_tenant(current["tenant_slug"])
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    settings = tenant.get("settings") or {}
    connected = bool(settings.get("meta_whatsapp_access_token") and settings.get("meta_whatsapp_phone_number_id"))
    return {
        "app_id": os.getenv("META_APP_ID", "").strip(),
        "config_id": META_WHATSAPP_CONFIG_ID,
        "graph_version": META_GRAPH_API_VERSION,
        "signup_version": META_WHATSAPP_EMBEDDED_SIGNUP_VERSION,
        "ready": bool(os.getenv("META_APP_ID", "").strip() and os.getenv("META_APP_SECRET", "").strip() and os.getenv("META_VERIFY_TOKEN", "").strip() and META_WHATSAPP_CONFIG_ID),
        "webhook_url": f"{os.getenv('BACKEND_URL', '').rstrip('/')}/v1/meta/webhook" if os.getenv("BACKEND_URL", "").strip() else "",
        "connected": connected,
        "provider": settings.get("whatsapp_provider") if connected else None,
        "phone_number_id": settings.get("meta_whatsapp_phone_number_id") if connected else None,
        "display_phone_number": settings.get("meta_whatsapp_display_phone_number") if connected else None,
        "waba_id": settings.get("meta_whatsapp_waba_id") if connected else None,
        "registered": bool(settings.get("meta_whatsapp_registered_at")) if connected else False,
        "token_expires_at": settings.get("meta_whatsapp_token_expires_at") if connected else None,
    }


@app.post("/v1/admin/whatsapp/cloud/complete")
async def whatsapp_cloud_complete(body: dict, current = Depends(require_user)):
    code = str(body.get("code") or "").strip()
    waba_id = str(body.get("waba_id") or "").strip()
    phone_number_id = str(body.get("phone_number_id") or "").strip()
    business_id = str(body.get("business_id") or "").strip()
    if not code or not waba_id.isdigit() or not phone_number_id.isdigit():
        raise HTTPException(400, "Faltan el código de autorización o los IDs válidos de WhatsApp.")
    app_id = os.getenv("META_APP_ID", "").strip()
    app_secret = os.getenv("META_APP_SECRET", "").strip()
    if not app_id or not app_secret or not META_WHATSAPP_CONFIG_ID:
        raise HTTPException(503, "Falta configurar META_APP_ID, META_APP_SECRET o META_WHATSAPP_CONFIG_ID en el backend.")
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    graph_base = f"https://graph.facebook.com/{META_GRAPH_API_VERSION}"
    async with httpx.AsyncClient(timeout=20.0) as cx:
        token_resp = await cx.get(
            f"{graph_base}/oauth/access_token",
            params={"client_id": app_id, "client_secret": app_secret, "code": code},
        )
        if token_resp.status_code >= 400:
            log.warning("WhatsApp Embedded Signup token exchange failed: HTTP %s", token_resp.status_code)
            raise HTTPException(400, "Meta no pudo validar el código de autorización. Intenta conectar nuevamente.")
        token_data = token_resp.json()
        access_token = str(token_data.get("access_token") or "")
        expires_in = token_data.get("expires_in")
        token_expires_at = None
        if expires_in:
            try:
                token_expires_at = (datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))).isoformat()
            except (TypeError, ValueError):
                token_expires_at = None
        if not access_token:
            raise HTTPException(400, "Meta no devolvió un token de acceso.")

        phones_resp = await cx.get(
            f"{graph_base}/{waba_id}/phone_numbers",
            params={"fields": "id,display_phone_number,verified_name"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if phones_resp.status_code >= 400:
            log.warning("WhatsApp WABA phone lookup failed: HTTP %s", phones_resp.status_code)
            raise HTTPException(400, "No se pudo verificar el número dentro de la cuenta de WhatsApp seleccionada.")
        phone_items = phones_resp.json().get("data") or []
        phone = next((item for item in phone_items if str(item.get("id")) == phone_number_id), None)
        if not phone:
            raise HTTPException(403, "El número seleccionado no pertenece a la cuenta de WhatsApp autorizada.")

        subscribe_resp = await cx.post(
            f"{graph_base}/{waba_id}/subscribed_apps",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if subscribe_resp.status_code >= 400:
            log.warning("WhatsApp WABA app subscription failed: HTTP %s", subscribe_resp.status_code)
            raise HTTPException(502, "Meta no confirmó la suscripción de webhooks. Reintenta la conexión.")

    tenant_slug = current["tenant_slug"]
    tenant = await fetch_tenant(tenant_slug)
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    settings = dict(tenant.get("settings") or {})
    settings.update({
        "meta_whatsapp_access_token": access_token,
        "meta_whatsapp_phone_number_id": phone_number_id,
        "meta_whatsapp_waba_id": waba_id,
        "meta_whatsapp_business_id": business_id,
        "meta_whatsapp_display_phone_number": str(phone.get("display_phone_number") or ""),
        "meta_whatsapp_verified_name": str(phone.get("verified_name") or ""),
        "meta_whatsapp_connected_at": datetime.now(timezone.utc).isoformat(),
        "meta_whatsapp_token_expires_at": token_expires_at,
    })
    await merge_tenant_settings(tenant_slug, settings)
    return {
        "ok": True,
        "connected": True,
        "phone_number_id": phone_number_id,
        "display_phone_number": phone.get("display_phone_number"),
        "waba_id": waba_id,
        "registered": False,
        "message": "WhatsApp Cloud API conectado. Falta registrar el número con tu PIN de 6 dígitos."
    }


@app.post("/v1/admin/whatsapp/cloud/register")
async def whatsapp_cloud_register(body: dict, current = Depends(require_user)):
    pin = str(body.get("pin") or "").strip()
    if not re.fullmatch(r"\d{6}", pin):
        raise HTTPException(400, "El PIN de registro debe contener exactamente 6 dígitos.")
    tenant = await fetch_tenant(current["tenant_slug"])
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    settings = dict(tenant.get("settings") or {})
    access_token = str(settings.get("meta_whatsapp_access_token") or "")
    phone_number_id = str(settings.get("meta_whatsapp_phone_number_id") or "")
    if not access_token or not phone_number_id:
        raise HTTPException(409, "Primero conecta una cuenta mediante Embedded Signup.")
    async with httpx.AsyncClient(timeout=20.0) as cx:
        response = await cx.post(
            f"https://graph.facebook.com/{META_GRAPH_API_VERSION}/{phone_number_id}/register",
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            json={"messaging_product": "whatsapp", "pin": pin},
        )
    if response.status_code >= 400:
        log.warning("WhatsApp phone registration failed: HTTP %s", response.status_code)
        raise HTTPException(400, "Meta no pudo registrar el número. Verifica el PIN y el estado del número en WhatsApp Manager.")
    settings["meta_whatsapp_registered_at"] = datetime.now(timezone.utc).isoformat()
    settings["whatsapp_provider"] = "meta_cloud"
    await merge_tenant_settings(current["tenant_slug"], settings)
    return {"ok": True, "registered": True, "message": "Número registrado correctamente en WhatsApp Cloud API."}


@app.delete("/v1/admin/whatsapp/cloud")
async def whatsapp_cloud_disconnect(current = Depends(require_user)):
    tenant = await fetch_tenant(current["tenant_slug"])
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    settings = dict(tenant.get("settings") or {})
    for key in (
        "meta_whatsapp_access_token", "meta_whatsapp_phone_number_id", "meta_whatsapp_waba_id",
        "meta_whatsapp_business_id", "meta_whatsapp_display_phone_number", "meta_whatsapp_verified_name",
        "meta_whatsapp_connected_at", "meta_whatsapp_registered_at", "meta_whatsapp_token_expires_at",
    ):
        settings.pop(key, None)
    if settings.get("whatsapp_provider") == "meta_cloud":
        settings.pop("whatsapp_provider", None)
    await merge_tenant_settings(current["tenant_slug"], settings)
    return {"ok": True, "connected": False}


#----------Integración Twilio WhatsApp --------------
@app.post("/v1/admin/twilio/configure")
async def twilio_configure(body: dict, current = Depends(require_user)):
    """
    Configura las credenciales de Twilio para un tenant.
    Body: { account_sid, auth_token, whatsapp_from }
    """
    tenant_slug = current["tenant_slug"]
    t = await fetch_tenant(tenant_slug)
    if not t:
        raise HTTPException(404, "Tenant no encontrado")

    account_sid = (body.get("account_sid") or "").strip()
    auth_token = (body.get("auth_token") or "").strip()
    whatsapp_from = (body.get("whatsapp_from") or "").strip()

    if not account_sid or not auth_token:
        raise HTTPException(400, "account_sid y auth_token son requeridos")

    # Validar formato del número de WhatsApp
    if whatsapp_from and not whatsapp_from.startswith("whatsapp:"):
        whatsapp_from = f"whatsapp:{whatsapp_from}"

    # Guardar en settings del tenant
    settings = (t.get("settings") or {}).copy()
    settings["twilio_account_sid"] = account_sid
    settings["twilio_auth_token"] = auth_token
    settings["whatsapp_provider"] = "twilio"
    if whatsapp_from:
        settings["twilio_whatsapp_from"] = whatsapp_from

    await merge_tenant_settings(tenant_slug, settings)

    return {
        "success": True,
        "message": "Credenciales de Twilio guardadas correctamente",
        "provider": "twilio",
        "webhook_url": f"{os.getenv('BACKEND_URL', 'https://acidia.app')}/v1/twilio/whatsapp/webhook?tenant={tenant_slug}"
    }


@app.post("/v1/admin/twilio/test")
async def twilio_test_connection(body: dict, current = Depends(require_user)):
    """
    Prueba la conexión con Twilio enviando un mensaje de prueba.
    Body: { to: "+525512345678" }
    """
    tenant_slug = current["tenant_slug"]
    t = await fetch_tenant(tenant_slug)
    if not t:
        raise HTTPException(404, "Tenant no encontrado")

    to = (body.get("to") or "").strip()
    if not to:
        raise HTTPException(400, "El campo 'to' es requerido")

    # Normalizar número
    to_e164 = norm_phone(to)
    if not to_e164:
        raise HTTPException(400, "Número de teléfono inválido")

    # Obtener cliente de Twilio según el proveedor activo del tenant
    client_t = get_twilio_client_for_tenant(t)
    if not client_t:
        raise HTTPException(400, "WhatsApp no está configurado para este tenant. Configura primero las credenciales de Twilio.")

    _, _, wa_from, _ = twilio_cfg_from_tenant(t)
    if not wa_from:
        raise HTTPException(400, "Número de WhatsApp no configurado")

    # Enviar mensaje de prueba
    try:
        test_message = f"✅ Conexión exitosa! Tu bot de {(t.get('name') or tenant_slug)} está listo para automatizar WhatsApp."

        message = client_t.messages.create(
            from_=wa_from,
            to=f"whatsapp:{to_e164}",
            body=test_message
        )

        return {
            "success": True,
            "message": "Mensaje de prueba enviado correctamente",
            "message_sid": message.sid,
            "to": to_e164
        }
    except Exception as e:
        log.error(f"Error enviando mensaje de prueba Twilio: {e}")
        return {
            "success": False,
            "error": str(e),
            "message": "Error al enviar mensaje de prueba. Verifica tus credenciales."
        }


# In-memory nonce store: state → tenant_slug  (TTL 10 min)
_SHOPIFY_OAUTH_STATE: dict[str, tuple[str, float]] = {}

async def _save_shopify_state(state: str, tenant_slug: str):
    """Guarda el state de OAuth en settings del tenant para sobrevivir reinicios."""
    try:
        t = await fetch_tenant(tenant_slug)
        if t:
            s = (t.get("settings") or {}).copy()
            s[f"_shopify_oauth_{state}"] = time.time()
            await merge_tenant_settings(tenant_slug, s)
    except Exception:
        pass
    _SHOPIFY_OAUTH_STATE[state] = (tenant_slug, time.time())

async def _pop_shopify_state(state: str) -> tuple[str, float] | None:
    """Lee y elimina el state de OAuth de DB o memoria."""
    # Buscar en memoria primero
    entry = _SHOPIFY_OAUTH_STATE.pop(state, None)
    if entry:
        return entry
    # Buscar en settings de todos los tenants (fallback para reinicios)
    try:
        async with db_engine.connect() as conn:
            rows = await conn.execute(text(
                "SELECT slug, settings FROM tenants WHERE settings::text LIKE :pat"
            ), {"pat": f"%_shopify_oauth_{state}%"})
            row = rows.fetchone()
            if row:
                slug = row[0]
                s = row[1] if isinstance(row[1], dict) else {}
                issued_at = s.get(f"_shopify_oauth_{state}", time.time())
                # Limpiar el state guardado
                s.pop(f"_shopify_oauth_{state}", None)
                await merge_tenant_settings(slug, s)
                return (slug, issued_at)
    except Exception:
        pass
    return None

@app.get("/v1/admin/shopify/oauth/start")
async def shopify_oauth_start(shop: str = Query(...), current = Depends(require_feature("shopify"))):
    """Inicia el flujo OAuth de Shopify. Devuelve la URL de autorización."""
    if not SHOPIFY_CLIENT_ID:
        raise HTTPException(500, "SHOPIFY_CLIENT_ID no configurado en el servidor.")

    domain = shop.strip().lower()
    if not domain.endswith(".myshopify.com"):
        domain = f"{domain}.myshopify.com"

    import secrets as _secrets
    state = _secrets.token_urlsafe(16)
    await _save_shopify_state(state, current["tenant_slug"])
    _SHOPIFY_OAUTH_STATE[state] = (current["tenant_slug"], time.time())

    backend_url = os.getenv("BACKEND_URL", os.getenv("RENDER_EXTERNAL_URL", "https://widget-backend-1-pip5.onrender.com")).rstrip("/")
    redirect_uri = f"{backend_url}/v1/admin/shopify/callback"
    scopes = "read_products"

    auth_url = (
        f"https://{domain}/admin/oauth/authorize"
        f"?client_id={SHOPIFY_CLIENT_ID}"
        f"&scope={scopes}"
        f"&redirect_uri={redirect_uri}"
        f"&state={state}"
    )
    return {"auth_url": auth_url, "domain": domain}


@app.get("/v1/admin/shopify/callback")
async def shopify_oauth_callback(
    request: Request,
    code: str = Query(...),
    shop: str = Query(...),
    state: str = Query(...),
    shopify_hmac: str = Query(default="", alias="hmac"),
):
    """Callback OAuth de Shopify — intercambia el code por un access token."""
    from starlette.responses import RedirectResponse

    # Validar dominio y firma HMAC antes de consumir el state o contactar al host.
    shop_domain = shop.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myshopify\.com", shop_domain):
        raise HTTPException(400, "Dominio de Shopify inválido")
    if not shopify_hmac or not SHOPIFY_CLIENT_SECRET:
        raise HTTPException(403, "Firma de Shopify ausente")
    signed_params = sorted(
        (key, value)
        for key, value in request.query_params.multi_items()
        if key not in {"hmac", "signature"}
    )
    message = "&".join(f"{key}={value}" for key, value in signed_params)
    expected_hmac = hmac.new(SHOPIFY_CLIENT_SECRET.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_hmac, shopify_hmac):
        raise HTTPException(403, "Firma de Shopify inválida")
    shop = shop_domain

    # Verificar state (DB primero, fallback a memoria)
    entry = await _pop_shopify_state(state)
    if not entry:
        raise HTTPException(400, "State inválido o expirado. Intenta de nuevo.")
    tenant_slug, issued_at = entry
    callback_tenant = await fetch_tenant(tenant_slug)
    callback_settings = (callback_tenant or {}).get("settings") or {}
    from plan_entitlements import has_feature
    if not callback_tenant or not has_feature(callback_settings.get("plan_key") or "starter_web", "shopify"):
        raise HTTPException(403, "Shopify no está incluido en el paquete de este tenant.")
    if time.time() - issued_at > 600:
        raise HTTPException(400, "State expirado. Intenta de nuevo.")

    if not SHOPIFY_CLIENT_SECRET:
        raise HTTPException(500, "SHOPIFY_CLIENT_SECRET no configurado.")

    # Intercambiar code por token
    try:
        async with httpx.AsyncClient(timeout=10.0) as cx:
            r = await cx.post(
                f"https://{shop}/admin/oauth/access_token",
                json={
                    "client_id": SHOPIFY_CLIENT_ID,
                    "client_secret": SHOPIFY_CLIENT_SECRET,
                    "code": code,
                },
            )
            r.raise_for_status()
            data = r.json()
    except Exception as e:
        raise HTTPException(502, f"Error al obtener token de Shopify: {e}")

    access_token = data.get("access_token", "")
    if not access_token:
        raise HTTPException(502, "Shopify no devolvió un token válido.")

    # Obtener nombre de la tienda
    shop_name = shop
    try:
        async with httpx.AsyncClient(timeout=6.0) as cx:
            r2 = await cx.get(
                f"https://{shop}/admin/api/2024-01/shop.json",
                headers={"X-Shopify-Access-Token": access_token},
            )
            shop_name = r2.json().get("shop", {}).get("name", shop)
    except Exception:
        pass

    # Guardar token en settings del tenant
    CATALOG_CACHE.pop(tenant_slug, None)
    await merge_tenant_settings(tenant_slug, {
        "shopify_domain": shop,
        "shopify_admin_token": access_token,
        "shopify_storefront_token": None,
        "shopify_store_url": f"https://{shop}",
        "shopify_shop_name": shop_name,
    })

    # Redirigir al dashboard con mensaje de éxito
    frontend_url = os.getenv("FRONTEND_URL", "https://acidia.app").rstrip("/")
    return RedirectResponse(url=f"{frontend_url}/dashboard?shopify_connected=true&shop={shop_name}")


@app.get("/v1/admin/shopify/status")
async def shopify_status(current = Depends(require_feature("shopify"))):
    """Devuelve únicamente el estado público de conexión, nunca credenciales."""
    tenant = await fetch_tenant(current["tenant_slug"])
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    settings = tenant.get("settings") or {}
    connected = bool(
        settings.get("shopify_domain")
        and (settings.get("shopify_admin_token") or settings.get("shopify_storefront_token"))
    )
    return {
        "connected": connected,
        "domain": settings.get("shopify_domain") if connected else None,
        "shop_name": settings.get("shopify_shop_name") if connected else None,
    }


@app.post("/v1/admin/shopify/connect")
async def shopify_connect(body: dict, current = Depends(require_feature("shopify"))):
    """
    Guarda y valida las credenciales de Shopify.
    Soporta Admin token (shopify_admin_token) o Storefront token (shopify_storefront_token).
    Body: { shopify_domain, shopify_admin_token | shopify_storefront_token, shopify_store_url? }
    """
    tenant_slug = current["tenant_slug"]
    domain = (body.get("shopify_domain") or "").strip().lower()
    admin_token = (body.get("shopify_admin_token") or "").strip()
    storefront_token = (body.get("shopify_storefront_token") or "").strip()
    store_url = (body.get("shopify_store_url") or "").strip()

    if not domain:
        raise HTTPException(400, "shopify_domain es requerido")
    if not admin_token and not storefront_token:
        raise HTTPException(400, "Debes proveer shopify_admin_token o shopify_storefront_token")

    if not domain.endswith(".myshopify.com") and "." not in domain:
        domain = f"{domain}.myshopify.com"

    shop_name = domain
    # Validar con Admin REST API
    if admin_token:
        try:
            async with httpx.AsyncClient(timeout=8.0) as cx:
                r = await cx.get(
                    f"https://{domain}/admin/api/2024-01/shop.json",
                    headers={"X-Shopify-Access-Token": admin_token},
                )
                if r.status_code == 401:
                    raise HTTPException(400, "Token de Admin inválido. Verifica que la app esté instalada y el token sea correcto.")
                if r.status_code != 200:
                    raise HTTPException(400, f"Shopify respondió con HTTP {r.status_code}. Verifica el dominio y el token.")
                shop_name = r.json().get("shop", {}).get("name", domain)
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(400, f"No se pudo conectar con Shopify: {e}")
    else:
        # Validar con Storefront API
        try:
            async with httpx.AsyncClient(timeout=8.0) as cx:
                r = await cx.post(
                    f"https://{domain}/api/2024-01/graphql.json",
                    json={"query": "{ shop { name } }"},
                    headers={"X-Shopify-Storefront-Access-Token": storefront_token, "Content-Type": "application/json"},
                )
                if r.status_code != 200:
                    raise HTTPException(400, f"Shopify rechazó el token (HTTP {r.status_code}).")
                shop_name = (r.json().get("data") or {}).get("shop", {}).get("name", domain)
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(400, f"No se pudo conectar con Shopify: {e}")

    CATALOG_CACHE.pop(tenant_slug, None)

    patch: dict = {"shopify_domain": domain}
    if admin_token:
        patch["shopify_admin_token"] = admin_token
        patch["shopify_storefront_token"] = None  # limpiar el otro
    else:
        patch["shopify_storefront_token"] = storefront_token
        patch["shopify_admin_token"] = None
    if store_url:
        patch["shopify_store_url"] = store_url

    await merge_tenant_settings(tenant_slug, patch)

    return {
        "success": True,
        "shop_name": shop_name,
        "domain": domain,
        "message": f"Tienda '{shop_name}' conectada correctamente.",
    }


@app.delete("/v1/admin/shopify/disconnect")
async def shopify_disconnect(current = Depends(require_feature("shopify"))):
    """Desconecta la integración de Shopify."""
    tenant_slug = current["tenant_slug"]
    CATALOG_CACHE.pop(tenant_slug, None)
    await merge_tenant_settings(tenant_slug, {
        "shopify_domain": None,
        "shopify_storefront_token": None,
        "shopify_admin_token": None,
        "shopify_store_url": None,
    })
    return {"success": True, "message": "Shopify desconectado."}


@app.get("/v1/admin/shopify/products")
async def shopify_list_products(current = Depends(require_feature("shopify"))):
    """Retorna los productos de Shopify para previsualizar la conexión."""
    tenant_slug = current["tenant_slug"]
    t = await fetch_tenant(tenant_slug)
    if not t:
        raise HTTPException(404, "Tenant no encontrado")
    s = (t.get("settings") or {})
    if not s.get("shopify_domain") or not (s.get("shopify_storefront_token") or s.get("shopify_admin_token")):
        raise HTTPException(400, "Shopify no está configurado. Conecta tu tienda primero.")
    try:
        items = await fetch_shopify_catalog(t)
    except Exception as e:
        raise HTTPException(502, f"Error al obtener productos de Shopify: {e}")
    return {
        "total": len(items),
        "products": [_format_product_card(p) for p in items],
    }



# ── Mercado Libre: OAuth, preguntas y respuestas ──────────────────────
async def _mercadolibre_access_token(tenant_slug: str) -> tuple[dict, str]:
    tenant = await fetch_tenant(tenant_slug)
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    settings = (tenant.get("settings") or {}).copy()
    from plan_entitlements import has_feature
    if not has_feature(settings.get("plan_key") or "starter_web", "mercadolibre"):
        raise HTTPException(403, "Mercado Libre no está incluido en el paquete de este tenant.")
    access_token = (settings.get("mercadolibre_access_token") or "").strip()
    refresh_token = (settings.get("mercadolibre_refresh_token") or "").strip()
    expires_at = settings.get("mercadolibre_expires_at")
    if not refresh_token:
        raise HTTPException(400, "Mercado Libre no está conectado.")
    try:
        expiry = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00")) if expires_at else datetime.min.replace(tzinfo=timezone.utc)
    except Exception:
        expiry = datetime.min.replace(tzinfo=timezone.utc)
    if not access_token or expiry <= datetime.now(timezone.utc) + timedelta(minutes=2):
        if not MERCADOLIBRE_CLIENT_ID or not MERCADOLIBRE_CLIENT_SECRET:
            raise HTTPException(503, "Credenciales OAuth de Mercado Libre no configuradas.")
        async with httpx.AsyncClient(timeout=15.0) as cx:
            response = await cx.post("https://api.mercadolibre.com/oauth/token", data={
                "grant_type": "refresh_token",
                "client_id": MERCADOLIBRE_CLIENT_ID,
                "client_secret": MERCADOLIBRE_CLIENT_SECRET,
                "refresh_token": refresh_token,
            })
        if response.status_code >= 400:
            log.error("Mercado Libre token refresh failed tenant=%s status=%s", tenant_slug, response.status_code)
            raise HTTPException(502, "No se pudo renovar la conexión con Mercado Libre.")
        token_data = response.json()
        settings.update({
            "mercadolibre_access_token": token_data.get("access_token", ""),
            "mercadolibre_refresh_token": token_data.get("refresh_token") or refresh_token,
            "mercadolibre_expires_at": (datetime.now(timezone.utc) + timedelta(seconds=int(token_data.get("expires_in") or 21600))).isoformat(),
        })
        await merge_tenant_settings(tenant_slug, {
            "mercadolibre_access_token": settings["mercadolibre_access_token"],
            "mercadolibre_refresh_token": settings["mercadolibre_refresh_token"],
            "mercadolibre_expires_at": settings["mercadolibre_expires_at"],
        })
        access_token = settings["mercadolibre_access_token"]
    return tenant, access_token


@app.get("/v1/admin/mercadolibre/connect")
async def mercadolibre_connect(current=Depends(require_feature("mercadolibre"))):
    if not MERCADOLIBRE_CLIENT_ID:
        raise HTTPException(503, "MERCADOLIBRE_CLIENT_ID no está configurado.")
    redirect_uri = MERCADOLIBRE_REDIRECT_URI or (
        os.getenv("BACKEND_URL", os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/") + "/v1/admin/mercadolibre/callback"
    )
    if not redirect_uri.startswith("https://"):
        raise HTTPException(503, "Configura MERCADOLIBRE_REDIRECT_URI con la URL HTTPS pública del callback.")
    state = jwt.encode({
        "tenant": current["tenant_slug"],
        "purpose": "mercadolibre_oauth",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
    }, AUTH_SECRET, algorithm="HS256")
    auth_url = (
        "https://auth.mercadolibre.com.mx/authorization"
        f"?response_type=code&client_id={quote_plus(MERCADOLIBRE_CLIENT_ID)}"
        f"&redirect_uri={quote_plus(redirect_uri)}&state={quote_plus(state)}"
    )
    return {"auth_url": auth_url}


@app.get("/v1/admin/mercadolibre/callback")
async def mercadolibre_callback(code: str = Query(...), state: str = Query(...)):
    from starlette.responses import RedirectResponse
    try:
        claims = jwt.decode(state, AUTH_SECRET, algorithms=["HS256"])
        tenant_slug = claims.get("tenant", "")
        if claims.get("purpose") != "mercadolibre_oauth" or not valid_slug(tenant_slug):
            raise ValueError("invalid state")
    except Exception:
        raise HTTPException(400, "Estado OAuth de Mercado Libre inválido o expirado.")
    callback_tenant = await fetch_tenant(tenant_slug)
    callback_settings = (callback_tenant or {}).get("settings") or {}
    from plan_entitlements import has_feature
    if not callback_tenant or not has_feature(callback_settings.get("plan_key") or "starter_web", "mercadolibre"):
        raise HTTPException(403, "Mercado Libre no está incluido en el paquete de este tenant.")
    if not MERCADOLIBRE_CLIENT_ID or not MERCADOLIBRE_CLIENT_SECRET:
        raise HTTPException(503, "Credenciales OAuth de Mercado Libre no configuradas.")
    redirect_uri = MERCADOLIBRE_REDIRECT_URI or (
        os.getenv("BACKEND_URL", os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/") + "/v1/admin/mercadolibre/callback"
    )
    async with httpx.AsyncClient(timeout=15.0) as cx:
        response = await cx.post("https://api.mercadolibre.com/oauth/token", data={
            "grant_type": "authorization_code",
            "client_id": MERCADOLIBRE_CLIENT_ID,
            "client_secret": MERCADOLIBRE_CLIENT_SECRET,
            "code": code,
            "redirect_uri": redirect_uri,
        })
    if response.status_code >= 400:
        log.error("Mercado Libre OAuth exchange failed status=%s", response.status_code)
        return RedirectResponse(f"{FRONTEND_BASE_URL}/dashboard?mercadolibre_error=oauth_failed")
    token_data = response.json()
    access_token = token_data.get("access_token", "")
    if not access_token:
        return RedirectResponse(f"{FRONTEND_BASE_URL}/dashboard?mercadolibre_error=missing_token")
    async with httpx.AsyncClient(timeout=10.0) as cx:
        user_response = await cx.get("https://api.mercadolibre.com/users/me", headers={"Authorization": f"Bearer {access_token}"})
    user_data = user_response.json() if user_response.status_code < 400 else {}
    await merge_tenant_settings(tenant_slug, {
        "mercadolibre_access_token": access_token,
        "mercadolibre_refresh_token": token_data.get("refresh_token", ""),
        "mercadolibre_expires_at": (datetime.now(timezone.utc) + timedelta(seconds=int(token_data.get("expires_in") or 21600))).isoformat(),
        "mercadolibre_user_id": token_data.get("user_id") or user_data.get("id"),
        "mercadolibre_nickname": user_data.get("nickname", ""),
        "mercadolibre_site_id": user_data.get("site_id", "MLM"),
    })
    return RedirectResponse(f"{FRONTEND_BASE_URL}/dashboard?mercadolibre_connected=true")


@app.get("/v1/admin/mercadolibre/status")
async def mercadolibre_status(current=Depends(require_feature("mercadolibre"))):
    tenant = await fetch_tenant(current["tenant_slug"])
    settings = (tenant or {}).get("settings") or {}
    return {
        "connected": bool(settings.get("mercadolibre_refresh_token")),
        "nickname": settings.get("mercadolibre_nickname", ""),
        "user_id": settings.get("mercadolibre_user_id"),
        "site_id": settings.get("mercadolibre_site_id", "MLM"),
    }


@app.post("/v1/admin/mercadolibre/disconnect")
async def mercadolibre_disconnect(current=Depends(require_feature("mercadolibre"))):
    tenant = await fetch_tenant(current["tenant_slug"])
    settings = (tenant or {}).get("settings") or {}
    keys = [
        "mercadolibre_access_token", "mercadolibre_refresh_token", "mercadolibre_expires_at",
        "mercadolibre_user_id", "mercadolibre_nickname", "mercadolibre_site_id",
    ]
    await merge_tenant_settings(current["tenant_slug"], {key: None for key in keys})
    return {"ok": True}


@app.get("/v1/admin/mercadolibre/questions")
async def mercadolibre_questions(current=Depends(require_feature("mercadolibre"))):
    tenant, access_token = await _mercadolibre_access_token(current["tenant_slug"])
    settings = (tenant.get("settings") or {})
    seller_id = settings.get("mercadolibre_user_id")
    if not seller_id:
        raise HTTPException(400, "No se pudo identificar la cuenta vendedora de Mercado Libre.")
    async with httpx.AsyncClient(timeout=15.0) as cx:
        response = await cx.get(
            "https://api.mercadolibre.com/questions/search",
            params={"seller_id": seller_id, "status": "UNANSWERED", "sort_fields": "date_created", "sort_types": "DESC"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if response.status_code >= 400:
        log.error("Mercado Libre questions failed tenant=%s status=%s", current["tenant_slug"], response.status_code)
        raise HTTPException(502, "No se pudieron consultar las preguntas de Mercado Libre.")
    return response.json()


async def _publish_mercadolibre_answer(tenant_slug: str, question_id: int, answer_text: str) -> dict:
    _, access_token = await _mercadolibre_access_token(tenant_slug)
    async with httpx.AsyncClient(timeout=15.0) as cx:
        response = await cx.post(
            "https://api.mercadolibre.com/answers",
            json={"question_id": question_id, "text": answer_text},
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        )
    if response.status_code >= 400:
        log.warning("Mercado Libre answer failed tenant=%s status=%s", tenant_slug, response.status_code)
        raise HTTPException(502, "Mercado Libre no aceptó la respuesta.")
    return response.json()


async def handle_mercadolibre_approval_command(tenant_slug: str, from_number: str, message: str) -> Optional[str]:
    match = re.fullmatch(r"\s*(APROBAR|RECHAZAR)\s+(\d+)\s*", message or "", flags=re.IGNORECASE)
    if not match or not db_engine:
        return None
    tenant = await fetch_tenant(tenant_slug)
    settings = (tenant or {}).get("settings") or {}
    from plan_entitlements import has_feature
    if not tenant or not has_feature(settings.get("plan_key") or "starter_web", "mercadolibre"):
        return "Mercado Libre no está incluido en el paquete de este negocio."
    onboarding = settings.get("onboarding") or {}
    authorized_phone = onboarding.get("notification_phone") or settings.get("orders_notify_phone") or settings.get("contact_phone")
    if not authorized_phone or norm_phone(str(authorized_phone)) != norm_phone(from_number):
        return "Este número no está autorizado para aprobar respuestas de Mercado Libre."
    action = match.group(1).upper()
    pending_id = int(match.group(2))
    if action == "RECHAZAR":
        async with db_engine.begin() as conn:
            result = await conn.execute(text("""
                UPDATE mercadolibre_pending_answers
                SET status = 'rejected'
                WHERE id = :id AND tenant_slug = :tenant AND status = 'pending'
                RETURNING id
            """), {"id": pending_id, "tenant": tenant_slug})
        return f"Respuesta {pending_id} rechazada. No se publicó en Mercado Libre." if result.fetchone() else "Esta solicitud ya fue procesada."

    async with db_engine.begin() as conn:
        row = (await conn.execute(text("""
            UPDATE mercadolibre_pending_answers
            SET status = 'processing'
            WHERE id = :id AND tenant_slug = :tenant AND status = 'pending'
            RETURNING question_id, draft_text
        """), {"id": pending_id, "tenant": tenant_slug})).first()
    if not row:
        return "Esta solicitud ya fue procesada o no existe."
    try:
        await _publish_mercadolibre_answer(tenant_slug, int(row.question_id), str(row.draft_text))
    except Exception:
        async with db_engine.begin() as conn:
            await conn.execute(text("""
                UPDATE mercadolibre_pending_answers
                SET status = 'pending'
                WHERE id = :id AND tenant_slug = :tenant AND status = 'processing'
            """), {"id": pending_id, "tenant": tenant_slug})
        raise
    async with db_engine.begin() as conn:
        await conn.execute(text("""
            UPDATE mercadolibre_pending_answers
            SET status = 'approved', approved_at = NOW()
            WHERE id = :id AND tenant_slug = :tenant AND status = 'processing'
        """), {"id": pending_id, "tenant": tenant_slug})
    return f"Respuesta {pending_id} publicada correctamente en Mercado Libre."


@app.post("/v1/admin/mercadolibre/draft")
async def mercadolibre_create_draft(body: MercadoLibreDraftIn, current=Depends(require_feature("mercadolibre"))):
    tenant = await fetch_tenant(current["tenant_slug"])
    settings = (tenant or {}).get("settings") or {}
    onboarding = settings.get("onboarding") or {}
    target_phone = onboarding.get("notification_phone") or settings.get("orders_notify_phone") or settings.get("contact_phone")
    if not target_phone:
        raise HTTPException(400, "Configura primero el número de notificaciones en tu perfil de negocio.")
    draft_text = (body.draft_text or "").strip()
    if not draft_text:
        messages = [
            {"role": "system", "content": "Redacta una respuesta breve, clara y útil para una pregunta de comprador en Mercado Libre. No inventes disponibilidad, garantías, precios ni condiciones. Si falta información, indica que el vendedor confirmará el dato."},
            {"role": "user", "content": f"Producto: {body.item_title or 'No especificado'}\nPregunta: {body.question_text}\nRedacta solo la respuesta propuesta."},
        ]
        response = await tracked_chat_completion(current["tenant_slug"], messages)
        draft_text = (response.choices[0].message.content or "").strip()
    if not draft_text:
        raise HTTPException(502, "No se pudo generar una propuesta de respuesta.")
    if not db_engine:
        raise HTTPException(503, "Database not configured")
    async with db_engine.begin() as conn:
        row = (await conn.execute(text("""
            INSERT INTO mercadolibre_pending_answers
                (tenant_slug, question_id, question_text, draft_text, status)
            VALUES (:tenant, :question_id, :question_text, :draft_text, 'pending')
            ON CONFLICT (tenant_slug, question_id) DO UPDATE SET
                question_text = EXCLUDED.question_text,
                draft_text = EXCLUDED.draft_text,
                status = 'pending',
                created_at = NOW(),
                approved_at = NULL
            WHERE mercadolibre_pending_answers.status != 'approved'
            RETURNING id
        """), {
            "tenant": current["tenant_slug"],
            "question_id": body.question_id,
            "question_text": body.question_text,
            "draft_text": draft_text,
        })).first()
    if not row:
        raise HTTPException(409, "Esta pregunta ya fue respondida y aprobada.")
    approval_message = (
        f"AcidIA · Mercado Libre\nPregunta: {body.question_text}\n\n"
        f"Respuesta propuesta:\n{draft_text}\n\n"
        f"Responde APROBAR {row.id} para publicarla o RECHAZAR {row.id} para descartarla."
    )
    await twilio_send_whatsapp(current["tenant_slug"], str(target_phone), approval_message, category="utility")
    return {"ok": True, "pending_answer_id": row.id, "draft_text": draft_text, "sent_to": target_phone}


# ── Catálogo interno administrado por AcidIA (Stripe Connect) ──────────
STRIPE_CATALOG_MAX_PRODUCTS = 20


async def _get_current_stripe_catalog_context(current: dict):
    tenant_slug = current["tenant_slug"]
    tenant = await fetch_tenant(tenant_slug)
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    acct = _tenant_stripe_acct(tenant)
    if not acct:
        raise HTTPException(409, "Conecta Stripe antes de administrar tu catálogo.")
    from plan_entitlements import get_limit
    plan_key = (tenant.get("settings") or {}).get("plan_key") or "starter_web"
    product_limit = get_limit(plan_key, "catalog_products")
    if product_limit <= 0:
        raise HTTPException(403, "El catálogo no está incluido en tu paquete.")
    return tenant, acct, product_limit


def _stripe_catalog_product_payload(product, acct: str) -> dict:
    default_price = getattr(product, "default_price", None)
    if isinstance(default_price, str):
        try:
            default_price = stripe.Price.retrieve(default_price, stripe_account=acct)
        except Exception:
            default_price = None
    amount = getattr(default_price, "unit_amount", None) if default_price else None
    currency = (getattr(default_price, "currency", "mxn") if default_price else "mxn").upper()
    images = getattr(product, "images", []) or []
    metadata = dict(getattr(product, "metadata", {}) or {})
    appointment_fields = [field for field in str(metadata.get("acidia_appointment_fields") or "name,email").split(",") if field]
    try:
        appointment_duration = int(metadata.get("acidia_appointment_duration") or 30)
    except (TypeError, ValueError):
        appointment_duration = 30
    return {
        "id": product.id,
        "name": getattr(product, "name", "") or "",
        "description": getattr(product, "description", "") or "",
        "image": images[0] if images else "",
        "price_id": getattr(default_price, "id", "") if default_price else "",
        "amount": amount / 100 if amount is not None else None,
        "currency": currency,
        "price_display": f"${amount / 100:,.2f} {currency}" if amount is not None else "Sin precio",
        "active": bool(getattr(product, "active", True)),
        "created": getattr(product, "created", None),
        "appointment": {
            "enabled": str(metadata.get("acidia_appointment_enabled") or "false").lower() == "true",
            "type": metadata.get("acidia_appointment_type") or "",
            "duration_minutes": appointment_duration,
            "collect_fields": appointment_fields,
        },
    }


def _catalog_appointment_metadata(body: dict) -> dict:
    appointment = body.get("appointment") if isinstance(body.get("appointment"), dict) else {}
    enabled = bool(appointment.get("enabled"))
    appointment_type = str(appointment.get("type") or "").strip()
    try:
        duration = int(appointment.get("duration_minutes") or 30)
    except (TypeError, ValueError):
        duration = 30
    raw_fields = appointment.get("collect_fields") or ["name", "email"]
    allowed_fields = {"name", "email", "whatsapp", "phone", "company", "notes"}
    fields = [str(field) for field in raw_fields if str(field) in allowed_fields] if isinstance(raw_fields, list) else []
    if enabled and not appointment_type:
        raise HTTPException(400, "Indica el tipo de cita para este producto.")
    if duration not in {15, 30, 45, 60, 90, 120}:
        raise HTTPException(400, "La duración de la cita no es válida.")
    if enabled and not fields:
        raise HTTPException(400, "Selecciona al menos un dato para recopilar.")
    return {
        "acidia_appointment_enabled": "true" if enabled else "false",
        "acidia_appointment_type": appointment_type if enabled else "",
        "acidia_appointment_duration": str(duration),
        "acidia_appointment_fields": ",".join(fields or ["name", "email"]),
    }


def _stripe_catalog_active_products(acct: str):
    response = stripe.Product.list(active=True, limit=100, stripe_account=acct)
    return list(response.auto_paging_iter())


@app.get("/v1/admin/catalog/products")
async def stripe_catalog_list(current=Depends(require_user)):
    tenant, acct, product_limit = await _get_current_stripe_catalog_context(current)
    try:
        products = _stripe_catalog_active_products(acct)
        return {
            "products": [_stripe_catalog_product_payload(p, acct) for p in products],
            "total": len(products),
            "limit": product_limit,
            "source": "stripe",
        }
    except Exception as e:
        log.exception("Stripe catalog list failed for %s", tenant["slug"])
        raise HTTPException(502, "No se pudo consultar el catálogo de Stripe.") from e


@app.post("/v1/admin/catalog/products")
async def stripe_catalog_create(body: dict, current=Depends(require_user)):
    tenant, acct, product_limit = await _get_current_stripe_catalog_context(current)
    name = str(body.get("name") or "").strip()
    description = str(body.get("description") or "").strip()
    image = str(body.get("image") or "").strip()
    currency = str(body.get("currency") or "mxn").strip().lower()
    try:
        amount = float(body.get("amount"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Ingresa un precio válido.")
    if not name:
        raise HTTPException(400, "El nombre del producto es obligatorio.")
    if amount <= 0 or amount > 99999999:
        raise HTTPException(400, "El precio debe ser mayor que cero.")
    if not re.fullmatch(r"[a-z]{3}", currency):
        raise HTTPException(400, "La moneda debe ser un código de tres letras.")
    if image and not image.startswith(("https://", "http://")):
        raise HTTPException(400, "La imagen debe ser una URL HTTP o HTTPS.")
    try:
        active_products = _stripe_catalog_active_products(acct)
        if len(active_products) >= product_limit:
            raise HTTPException(409, f"Tu paquete admite hasta {product_limit} productos activos.")
        product_args = {"name": name, "description": description, "metadata": {"acidia_managed": "true", "tenant_slug": tenant["slug"], **_catalog_appointment_metadata(body)}, "stripe_account": acct}
        if image:
            product_args["images"] = [image]
        product = stripe.Product.create(**product_args)
        price = stripe.Price.create(
            product=product.id,
            unit_amount=round(amount * 100),
            currency=currency,
            stripe_account=acct,
        )
        product = stripe.Product.modify(product.id, default_price=price.id, stripe_account=acct)
        CATALOG_CACHE.pop(tenant["slug"], None)
        return {"product": _stripe_catalog_product_payload(product, acct), "total": len(active_products) + 1, "limit": product_limit}
    except HTTPException:
        raise
    except Exception as e:
        log.exception("Stripe catalog create failed for %s", tenant["slug"])
        raise HTTPException(502, "Stripe no pudo crear el producto. Verifica los datos e inténtalo de nuevo.") from e


@app.put("/v1/admin/catalog/products/{product_id}")
async def stripe_catalog_update(product_id: str, body: dict, current=Depends(require_user)):
    tenant, acct, _ = await _get_current_stripe_catalog_context(current)
    name = str(body.get("name") or "").strip()
    description = str(body.get("description") or "").strip()
    image = str(body.get("image") or "").strip()
    currency = str(body.get("currency") or "mxn").strip().lower()
    try:
        amount = float(body.get("amount"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Ingresa un precio válido.")
    if not name:
        raise HTTPException(400, "El nombre del producto es obligatorio.")
    if amount <= 0 or amount > 99999999:
        raise HTTPException(400, "El precio debe ser mayor que cero.")
    if not re.fullmatch(r"[a-z]{3}", currency):
        raise HTTPException(400, "La moneda debe ser un código de tres letras.")
    if image and not image.startswith(("https://", "http://")):
        raise HTTPException(400, "La imagen debe ser una URL HTTP o HTTPS.")
    try:
        existing = stripe.Product.retrieve(product_id, expand=["default_price"], stripe_account=acct)
        old_price = getattr(existing, "default_price", None)
        old_price_id = old_price if isinstance(old_price, str) else getattr(old_price, "id", None)
        metadata = dict(getattr(existing, "metadata", {}) or {})
        metadata.update(_catalog_appointment_metadata(body))
        product_args = {"name": name, "description": description, "images": [image] if image else [], "metadata": metadata, "stripe_account": acct}
        product = stripe.Product.modify(product_id, **product_args)
        price = stripe.Price.create(product=product_id, unit_amount=round(amount * 100), currency=currency, stripe_account=acct)
        product = stripe.Product.modify(product_id, default_price=price.id, stripe_account=acct)
        if old_price_id and old_price_id != price.id:
            try:
                stripe.Price.modify(old_price_id, active=False, stripe_account=acct)
            except Exception as price_error:
                log.warning("Could not archive previous Stripe price %s: %s", old_price_id, price_error)
        CATALOG_CACHE.pop(tenant["slug"], None)
        return {"product": _stripe_catalog_product_payload(product, acct)}
    except Exception as e:
        log.exception("Stripe catalog update failed for %s", tenant["slug"])
        raise HTTPException(502, "Stripe no pudo actualizar el producto.") from e


@app.delete("/v1/admin/catalog/products/{product_id}")
async def stripe_catalog_archive(product_id: str, current=Depends(require_user)):
    tenant, acct = await _get_current_stripe_catalog_context(current)
    try:
        stripe.Product.modify(product_id, active=False, stripe_account=acct)
        CATALOG_CACHE.pop(tenant["slug"], None)
        return {"success": True, "message": "Producto archivado en Stripe."}
    except Exception as e:
        log.exception("Stripe catalog archive failed for %s", tenant["slug"])
        raise HTTPException(502, "Stripe no pudo archivar el producto.") from e


@app.put("/v1/admin/catalog/source")
async def stripe_catalog_set_source(body: dict, current=Depends(require_user)):
    tenant_slug = current["tenant_slug"]
    tenant = await fetch_tenant(tenant_slug)
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    source = str(body.get("source") or "").lower()
    if source not in ("stripe", "shopify"):
        raise HTTPException(400, "La fuente debe ser stripe o shopify.")
    settings = tenant.get("settings") or {}
    if source == "shopify":
        from plan_entitlements import has_feature
        if not has_feature(settings.get("plan_key") or "starter_web", "shopify"):
            raise HTTPException(403, "Shopify no está incluido en tu paquete.")
    if source == "stripe" and not _tenant_stripe_acct(tenant):
        raise HTTPException(409, "Conecta Stripe antes de seleccionar este catálogo.")
    if source == "shopify" and not (settings.get("shopify_domain") and (settings.get("shopify_admin_token") or settings.get("shopify_storefront_token"))):
        raise HTTPException(409, "Conecta Shopify antes de seleccionar este catálogo.")
    await merge_tenant_settings(tenant_slug, {"catalog_source": source})
    CATALOG_CACHE.pop(tenant_slug, None)
    return {"source": source, "success": True}


@app.get("/v1/admin/catalog/source")
async def stripe_catalog_get_source(current=Depends(require_user)):
    tenant = await fetch_tenant(current["tenant_slug"])
    if not tenant:
        raise HTTPException(404, "Tenant no encontrado")
    settings = tenant.get("settings") or {}
    from plan_entitlements import has_feature
    shopify_entitled = has_feature(settings.get("plan_key") or "starter_web", "shopify")
    shopify_available = bool(shopify_entitled and settings.get("shopify_domain") and (settings.get("shopify_admin_token") or settings.get("shopify_storefront_token")))
    stripe_available = bool(_tenant_stripe_acct(tenant))
    source = str(settings.get("catalog_source") or ("shopify" if shopify_available else "stripe")).lower()
    if source == "shopify" and not shopify_entitled:
        source = "stripe"
    if source == "shopify" and not shopify_available and stripe_available:
        source = "stripe"
    elif source == "stripe" and not stripe_available and shopify_available:
        source = "shopify"
    return {"source": source, "stripe_available": stripe_available, "shopify_available": shopify_available}



def _verify_shopify_hmac(body: bytes, hmac_header: str, secret: str) -> bool:
    """Valida la firma HMAC-SHA256 que Shopify envía en X-Shopify-Hmac-SHA256."""
    import hmac as _hmac, hashlib, base64
    computed = base64.b64encode(
        _hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    ).decode()
    return _hmac.compare_digest(computed, hmac_header)


async def _acidia_send_whatsapp(to_e164: str, text: str) -> dict:
    """
    Envía WA desde el número global de Acidia (conmutador),
    independiente del tenant. Usa TWILIO_ACCOUNT_SID / TWILIO_WHATSAPP_FROM del entorno.
    """
    client_global = getattr(app.state, "twilio", None)
    if not client_global:
        raise RuntimeError("Twilio global de Acidia no configurado (TWILIO_ACCOUNT_SID)")
    wa_from = os.getenv("TWILIO_WHATSAPP_FROM", "").strip()
    if not wa_from:
        raise RuntimeError("TWILIO_WHATSAPP_FROM no configurado")
    if not wa_from.startswith("whatsapp:"):
        wa_from = f"whatsapp:{wa_from}"
    to_fmt = f"whatsapp:{to_e164}" if not to_e164.startswith("whatsapp:") else to_e164
    msg = await asyncio.to_thread(
        client_global.messages.create,
        from_=wa_from,
        to=to_fmt,
        body=text,
    )
    return {"sid": msg.sid}


@app.post("/v1/shopify/orders/webhook")
async def shopify_orders_webhook(request: Request, tenant: str = Query(...)):
    """
    Webhook de Shopify para órdenes nuevas (orders/create).
    Shopify → POST /v1/shopify/orders/webhook?tenant={slug}

    Ejecuta DOS flujos de notificación independientes:
      1. Acidia (conmutador global) → número de notificaciones del tenant
         (orders_notify_phone en settings del tenant)
      2. Bot del tenant (su propio Twilio/WA Business) → cliente final
         (teléfono en la orden de Shopify)
    """
    if not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")

    raw = await request.body()
    hmac_header = request.headers.get("X-Shopify-Hmac-SHA256", "")

    t = await fetch_tenant(tenant)
    if not t:
        raise HTTPException(404, "Tenant no encontrado")

    # Validar firma HMAC
    secret = ((t.get("settings") or {}).get("shopify_webhook_secret") or "").strip()
    if not secret:
        secret = (os.getenv("SHOPIFY_CLIENT_SECRET") or "").strip()
    if not secret:
        log.warning(f"[shopify-webhook] tenant={tenant} sin shopify_webhook_secret")
        raise HTTPException(500, "Webhook secret no configurado para este tenant")
    if not hmac_header or not _verify_shopify_hmac(raw, hmac_header, secret):
        log.warning(f"[shopify-webhook] firma ausente o inválida para tenant={tenant}")
        raise HTTPException(403, "Invalid HMAC signature")

    from plan_entitlements import has_feature
    if not has_feature((t.get("settings") or {}).get("plan_key") or "starter_web", "shopify"):
        return {"ok": True, "ignored": "shopify_not_included_in_plan"}

    try:
        order = json.loads(raw)
    except Exception:
        raise HTTPException(400, "Payload inválido")

    # Datos comunes de la orden
    order_number = order.get("order_number") or order.get("id", "")
    total        = order.get("total_price", "0.00")
    currency     = order.get("currency", "")
    tenant_name  = (t.get("name") or tenant).title()
    customer     = order.get("customer") or {}
    first_name   = customer.get("first_name") or "Cliente"
    customer_phone_raw = (
        customer.get("phone")
        or order.get("phone")
        or (order.get("billing_address") or {}).get("phone")
        or ""
    )
    items     = order.get("line_items", [])
    items_txt = ", ".join(f"{i.get('title','?')} x{i.get('quantity',1)}" for i in items[:3])
    if len(items) > 3:
        items_txt += f" y {len(items) - 3} más"

    asyncio.create_task(store_event(
        tenant, f"shopify:{order_number}", "shopify_order_in",
        {"order_number": order_number, "total": total, "currency": currency},
    ))

    result: dict = {"ok": True, "order_number": order_number}

    # ── Flujo 1: Acidia (conmutador) → número de notificaciones del tenant ──────
    notify_phone_raw = ((t.get("settings") or {}).get("orders_notify_phone") or "").strip()
    notify_phone = norm_phone(notify_phone_raw)
    if notify_phone and len(notify_phone) >= 8:
        msg_tenant = (
            f"🔔 Nueva orden en *{tenant_name}*\n"
            f"📦 Orden #{order_number}\n"
            f"👤 Cliente: {first_name}\n"
            f"🛍 {items_txt}\n"
            f"💰 Total: {total} {currency}"
        )
        try:
            await _acidia_send_whatsapp(f"+{notify_phone}", msg_tenant)
            asyncio.create_task(log_message(tenant, f"shopify:{order_number}", "whatsapp", "out", msg_tenant, author="acidia-bot"))
            result["tenant_notified"] = True
            result["tenant_to"] = f"+{notify_phone}"
            log.info(f"[shopify-webhook] notificación tenant → +{notify_phone} (orden #{order_number})")
        except Exception as e:
            log.error(f"[shopify-webhook] error notificando tenant: {e}")
            result["tenant_notified"] = False
            result["tenant_error"] = str(e)
    else:
        result["tenant_notified"] = False
        result["tenant_reason"] = "orders_notify_phone no configurado"
        log.info(f"[shopify-webhook] tenant={tenant} sin orders_notify_phone — sin notificación al tenant")

    # ── Flujo 2: Bot del tenant → cliente final ──────────────────────────────────
    customer_phone = norm_phone(customer_phone_raw)
    if customer_phone and len(customer_phone) >= 8:
        msg_customer = (
            f"🛒 ¡Hola {first_name}! Tu pedido #{order_number} fue confirmado.\n"
            f"📦 {items_txt}\n"
            f"💰 Total: {total} {currency}\n\n"
            f"¿Tienes alguna pregunta? Responde este mensaje y te ayudamos."
        )
        try:
            await twilio_send_whatsapp(tenant, f"+{customer_phone}", msg_customer, category="utility")
            asyncio.create_task(store_event(tenant, f"shopify:{order_number}", "shopify_order_wa_out", {"to": customer_phone, "order_number": order_number}))
            asyncio.create_task(log_message(tenant, f"shopify:{order_number}", "whatsapp", "out", msg_customer, author="bot"))
            result["customer_notified"] = True
            result["customer_to"] = f"+{customer_phone}"
            log.info(f"[shopify-webhook] notificación cliente → +{customer_phone} (orden #{order_number})")
        except Exception as e:
            log.error(f"[shopify-webhook] error notificando cliente: {e}")
            result["customer_notified"] = False
            result["customer_error"] = str(e)
    else:
        result["customer_notified"] = False
        result["customer_reason"] = "teléfono del cliente no disponible en la orden"
        log.info(f"[shopify-webhook] orden #{order_number} sin teléfono de cliente")

    return result


@app.get("/v1/admin/shopify/order-webhook-url")
async def shopify_order_webhook_url(current = Depends(require_feature("shopify"))):
    """Devuelve la URL del webhook de órdenes de Shopify y las instrucciones de configuración."""
    tenant_slug = current["tenant_slug"]
    backend_url = os.getenv("BACKEND_URL", "https://acidia.app")
    webhook_url = f"{backend_url}/v1/shopify/orders/webhook?tenant={tenant_slug}"
    return {
        "webhook_url": webhook_url,
        "topic": "orders/create",
        "instructions": [
            "1. Ve a tu admin de Shopify → Configuración → Notificaciones → Webhooks",
            "2. Crea un nuevo webhook: evento 'Creación de pedido' (orders/create), formato JSON",
            f"3. URL del webhook: {webhook_url}",
            "4. Copia el 'Signing secret' que Shopify genera y guárdalo en settings del tenant como 'shopify_webhook_secret'",
            "5. Para recibir notificaciones como dueño/admin: guarda tu número en settings del tenant como 'orders_notify_phone' (ej. +521234567890) — Acidia te enviará un WA por cada orden nueva",
            "6. Para notificar al cliente final: asegúrate de que tu Twilio esté configurado (el bot del tenant es quien envía ese mensaje)",
        ],
        "flows": {
            "tenant_alert": "Acidia (conmutador global) → orders_notify_phone del tenant",
            "customer_confirmation": "Bot del tenant (su Twilio/WA Business) → teléfono del cliente en la orden",
        },
    }


@app.get("/v1/admin/twilio/webhook-url")
async def twilio_get_webhook_url(current = Depends(require_user)):
    """
    Obtiene la URL del webhook para configurar en Twilio.
    """
    tenant_slug = current["tenant_slug"]
    backend_url = os.getenv("BACKEND_URL", "https://acidia.app")

    return {
        "webhook_url": f"{backend_url}/v1/twilio/whatsapp/webhook?tenant={tenant_slug}",
        "instructions": [
            "1. Ve a https://console.twilio.com/us1/develop/sms/settings/whatsapp-sender",
            "2. Selecciona tu número de WhatsApp",
            "3. En 'When a message comes in', pega la URL del webhook",
            "4. Método: HTTP POST",
            "5. Guarda los cambios"
        ]
    }


@app.get("/v1/admin/twilio/status")
async def twilio_get_status(current = Depends(require_user)):
    """
    Verifica el estado de la configuración de Twilio para el tenant.
    """
    tenant_slug = current["tenant_slug"]
    t = await fetch_tenant(tenant_slug)
    if not t:
        raise HTTPException(404, "Tenant no encontrado")

    settings = t.get("settings") or {}
    provider = (settings.get("whatsapp_provider") or "").strip().lower()
    has_account_sid = bool(settings.get("twilio_account_sid"))
    has_auth_token = bool(settings.get("twilio_auth_token"))
    has_whatsapp_from = bool(settings.get("twilio_whatsapp_from"))
    acidia_available = bool(TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_WHATSAPP_FROM)

    if not provider:
        provider = "twilio" if has_account_sid and has_auth_token and has_whatsapp_from else "none"
    if provider == "demo":
        provider = "none"

    is_configured = (
        (provider == "twilio" and has_account_sid and has_auth_token and has_whatsapp_from)
    )
    active_whatsapp_from = settings.get("twilio_whatsapp_from")

    return {
        "configured": is_configured,
        "provider": provider,
        "demo_available": acidia_available,
        "acidia_available": acidia_available,
        "has_account_sid": has_account_sid,
        "has_auth_token": has_auth_token,
        "has_whatsapp_from": has_whatsapp_from,
        "whatsapp_from": active_whatsapp_from if is_configured else None,
        "webhook_url": f"{os.getenv('BACKEND_URL', 'https://acidia.app')}/v1/twilio/whatsapp/webhook?tenant={tenant_slug}"
    }


@app.get("/v1/public/whatsapp-link")
async def public_whatsapp_link(
    tenant: str = Query(default=""),
    text: str = Query(default="Hola, quiero probar el bot de AcidIA."),
):
    """
    Devuelve el link público para que visitantes hablen con el bot por WhatsApp.
    No da acceso al dashboard ni a configuración; solo construye wa.me.
    """
    tenant_slug = (tenant or os.getenv("PUBLIC_WHATSAPP_TENANT", "acidia")).strip()
    if tenant_slug and not valid_slug(tenant_slug):
        raise HTTPException(400, "Invalid tenant")

    t = await fetch_tenant(tenant_slug) if tenant_slug else None
    url = tenant_whatsapp_url(t, prefill=text) if t else None
    if not url:
        url = build_whatsapp_url(os.getenv("PUBLIC_WHATSAPP_NUMBER"), prefill=text)
    if not url:
        raise HTTPException(404, "WhatsApp público no configurado")

    return {
        "url": url,
        "tenant": tenant_slug or None,
    }

#Endpoint público que usará tu web/widget:
@app.post("/v1/stripe/checkout/by-plan")
async def stripe_checkout_by_plan(body: dict, tenant: str = Query(...)):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    t = await fetch_tenant(tenant)
    if not t:
        raise HTTPException(404, "Tenant no encontrado")

    acct = _tenant_stripe_acct(t)
    if not acct:
        raise HTTPException(400, "Tenant no tiene Stripe conectado (stripe_acct)")

    plan = (body.get("plan") or "").strip().lower()  # "starter" | "meta"
    qty = max(1, int(body.get("quantity", 1)))
    if plan not in {"starter", "meta"}:
        raise HTTPException(400, "Parámetros inválidos")

    prices = _tenant_stripe_prices(t)
    if plan not in prices:
        prices = await ensure_prices_for_tenant(t)

    price_id = prices[plan]

    session = stripe.checkout.Session.create(
        mode="subscription",
        line_items=[{"price": price_id, "quantity": qty}],
        success_url=f"{SITE_URL}/pago-exitoso?sid={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{SITE_URL}/pago-cancelado",
        metadata={"tenant": tenant, "plan": plan},
        stripe_account=acct,
    )
    return {"id": session.id, "url": session.url}


def generate_slug_from_name(business_name: str) -> str:
    """Genera un slug único a partir del nombre del negocio"""
    import re
    # Convertir a minúsculas y reemplazar espacios/caracteres especiales por guiones
    slug = business_name.lower()
    slug = re.sub(r'[^a-z0-9]+', '-', slug)
    slug = slug.strip('-')
    # Limitar a 50 caracteres
    slug = slug[:50]
    return slug


def normalize_website_url(raw: Optional[str]) -> Optional[str]:
    website = (raw or "").strip()
    if not website:
        return None
    if re.match(r"^https?://", website, re.I):
        return website
    return f"https://{website}"


async def send_email_notification(to_email: str, subject: str, body: str) -> bool:
    """Envía un email de notificación usando Resend"""
    if not RESEND_API_KEY or not RESEND_FROM_EMAIL:
        log.warning(f"[EMAIL] Resend o RESEND_FROM_EMAIL no configurado. Email no enviado a: {to_email}")
        log.info(f"[EMAIL] Subject: {subject}")
        return False

    try:
        params = {
            "from": RESEND_FROM_EMAIL,
            "to": [to_email],
            "subject": subject,
            "html": body.replace("\n", "<br>"),
        }

        response = resend.Emails.send(params)
        log.info(f"[EMAIL] Enviado exitosamente a {to_email} - ID: {response.get('id')}")
        return bool(response.get("id"))
    except Exception as e:
        log.error(f"[EMAIL] Error enviando a {to_email}: {e}")
        # Nunca registrar el contenido: puede incluir contraseñas temporales o datos personales.
        log.info(f"[EMAIL] Subject: {subject}")
        return False


async def process_new_tenant_from_payment(
    registration_id: str,
    business_slug: str,
    plan: str,
    stripe_session_id: str,
    stripe_customer_id: str,
    stripe_subscription_id: str
):
    """
    Procesa un nuevo tenant después de que se complete el pago.
    Crea el tenant, el usuario admin, y envía emails de notificación.
    """
    try:
        if not db_engine:
            log.error("Database not configured")
            return

        async with db_engine.begin() as conn:
            # 1. Obtener datos del pre-registro
            result = await conn.execute(
                text("""
                    SELECT full_name, phone, email, business_name, business_slug,
                           whatsapp_number, website, plan
                    FROM pre_registrations
                    WHERE id = :id AND status != 'completed'
                    FOR UPDATE
                """),
                {"id": registration_id}
            )
            prereg = result.fetchone()

            if not prereg:
                log.error(f"Pre-registro no encontrado: {registration_id}")
                return

            full_name, phone, email, business_name, business_slug, whatsapp, website, plan = prereg
            canonical_plan = normalize_plan_key(plan)
            if not canonical_plan:
                raise ValueError(f"Plan inválido en pre-registro: {plan}")

            # 2. Crear el tenant
            await conn.execute(
                text("""
                    INSERT INTO tenants (slug, name, whatsapp, settings)
                    VALUES (:slug, :name, :whatsapp, :settings)
                    ON CONFLICT (slug) DO NOTHING
                """),
                {
                    "slug": business_slug,
                    "name": business_name,
                    "whatsapp": whatsapp,
                    "settings": json.dumps({
                        "brand_name": business_name,
                        "plan": canonical_plan,
                        "plan_key": canonical_plan,
                        "signup_source": "purchase",
                        "onboarding_complete": False,
                        "onboarding_step": 0,
                        "stripe_customer_id": stripe_customer_id,
                        "stripe_subscription_id": stripe_subscription_id,
                        "contact_name": full_name,
                        "contact_phone": phone,
                        "website": website or ""
                    })
                }
            )

            # 3. Crear el usuario administrador
            # Generar password temporal
            temp_password = secrets.token_urlsafe(12)
            password_hash = hash_password(temp_password)

            result = await conn.execute(
                text("""
                    INSERT INTO users (tenant_slug, email, password_hash, role, must_change_password)
                    VALUES (:tenant_slug, :email, :password_hash, :role, TRUE)
                    ON CONFLICT (email) DO NOTHING
                    RETURNING id
                """),
                {
                    "tenant_slug": business_slug,
                    "email": email,
                    "password_hash": password_hash,
                    "role": "tenant_admin"
                }
            )
            user_row = result.fetchone()
            user_id = user_row[0] if user_row else None
            if not user_id:
                raise ValueError("El correo ya tiene una cuenta; no se puede completar el alta de forma segura.")

            # 4. Actualizar pre-registro como completado
            await conn.execute(
                text("""
                    UPDATE pre_registrations
                    SET status = 'completed',
                        completed_at = NOW(),
                        stripe_customer_id = :customer_id,
                        stripe_subscription_id = :subscription_id,
                        updated_at = NOW()
                    WHERE id = :id
                """),
                {
                    "id": registration_id,
                    "customer_id": stripe_customer_id,
                    "subscription_id": stripe_subscription_id
                }
            )

        # 5. Enviar emails de notificación
        # Email al cliente
        customer_email_body = f"""
¡Bienvenido a AcidIA!

Hola {full_name},

Tu cuenta ha sido creada exitosamente. Aquí están tus credenciales de acceso:

URL: {SITE_URL}/login
Email: {email}
Password temporal: {temp_password}
Tenant/Negocio: {business_slug}

Por favor, cambia tu contraseña después del primer inicio de sesión.

Próximos pasos:
1. Inicia sesión en {SITE_URL}/login
2. Ve a la sección "Integraciones"
3. Conecta tu página de Facebook/Instagram
4. Configura tu WhatsApp en la configuración
5. Personaliza el prompt base de tu asistente IA

Plan contratado: {get_plan_definition(canonical_plan)['name']}

¡Gracias por confiar en AcidIA!

Saludos,
El equipo de AcidIA
"""

        await send_email_notification(
            to_email=email,
            subject="¡Bienvenido a AcidIA! - Credenciales de acceso",
            body=customer_email_body
        )

        # Email a nosotros (administradores)
        admin_email = ADMIN_EMAIL
        admin_email_body = f"""
Nuevo cliente registrado en AcidIA

Detalles del cliente:
- Nombre: {full_name}
- Email: {email}
- Teléfono: {phone}
- Negocio: {business_name}
- Slug: {business_slug}
- WhatsApp: {whatsapp or 'No proporcionado'}
- Website: {website or 'No proporcionado'}
- Paquete: {get_plan_definition(canonical_plan)['name']}

Stripe:
- Session ID: {stripe_session_id}
- Customer ID: {stripe_customer_id}
- Subscription ID: {stripe_subscription_id}

El tenant y usuario han sido creados automáticamente.
User ID: {user_id}
"""

        await send_email_notification(
            to_email=admin_email,
            subject=f"Nuevo cliente AcidIA: {business_name} ({canonical_plan})",
            body=admin_email_body
        )

        log.info(f"✅ Tenant creado exitosamente: {business_slug}")

    except Exception as e:
        log.error(f"Error procesando nuevo tenant: {e}")
        import traceback
        traceback.print_exc()
        raise


async def mark_pre_registration_payment_issue(
    registration_id: Optional[str] = None,
    stripe_session_id: Optional[str] = None,
    status: str = "payment_failed",
    reason: str = ""
) -> bool:
    """Guarda intento no completado y avisa al admin sin crear tenant ni usuario."""
    if not db_engine:
        log.error("Database not configured")
        return False

    registration_id = (registration_id or "").strip()
    stripe_session_id = (stripe_session_id or "").strip()
    if not registration_id and not stripe_session_id:
        return False

    try:
        async with db_engine.begin() as conn:
            query = """
                SELECT id, full_name, phone, email, business_name, business_slug,
                       whatsapp_number, website, plan, stripe_session_id, status
                FROM pre_registrations
                WHERE {where_clause}
                LIMIT 1
            """
            where_clause = "id = :registration_id" if registration_id else "stripe_session_id = :stripe_session_id"
            result = await conn.execute(
                text(query.format(where_clause=where_clause)),
                {"registration_id": registration_id, "stripe_session_id": stripe_session_id}
            )
            prereg = result.fetchone()
            if not prereg:
                log.warning(f"Pre-registro no encontrado para fallo/cancelación: reg={registration_id} session={stripe_session_id}")
                return False

            (
                reg_id, full_name, phone, email, business_name, business_slug,
                whatsapp, website, plan, stored_session_id, previous_status
            ) = prereg

            already_reported = previous_status == status

            await conn.execute(
                text("""
                    UPDATE pre_registrations
                    SET status = :status,
                        updated_at = NOW()
                    WHERE id = :id
                      AND status != 'completed'
                """),
                {"id": reg_id, "status": status}
            )

            await conn.execute(
                text("""
                    INSERT INTO events (tenant_slug, session_id, type, payload)
                    VALUES (:tenant, :sid, :type, CAST(:payload AS JSONB))
                """),
                {
                    "tenant": "acidia",
                    "sid": stored_session_id or stripe_session_id or str(reg_id),
                    "type": "pre_registration_payment_issue",
                    "payload": json.dumps({
                        "registration_id": str(reg_id),
                        "business_slug": business_slug,
                        "business_name": business_name,
                        "email": email,
                        "plan": plan,
                        "status": status,
                        "reason": reason,
                        "previous_status": previous_status,
                    })
                }
            )

        if already_reported:
            return True

        admin_email_body = f"""
Pago no completado en AcidIA

Estado: {status}
Motivo: {reason or 'No especificado'}

Datos capturados:
- Registro: {reg_id}
- Nombre: {full_name}
- Email: {email}
- Teléfono: {phone}
- Negocio: {business_name}
- Slug reservado: {business_slug}
- WhatsApp: {whatsapp or 'No proporcionado'}
- Website: {website or 'No proporcionado'}
- Plan/flujo: {plan}
- Stripe Session ID: {stored_session_id or stripe_session_id or 'No disponible'}

No se creó tenant ni usuario porque el pago no se completó.
"""
        await send_email_notification(
            to_email=ADMIN_EMAIL,
            subject=f"Pago no completado: {business_name}",
            body=admin_email_body
        )
        return True
    except Exception as e:
        log.error(f"Error guardando fallo/cancelación de pago: {e}")
        return False


@app.post("/v1/pre-registration", response_model=PreRegistrationOut)
async def create_pre_registration(body: PreRegistrationIn):
    """
    Crea un pre-registro antes de que el usuario pague.
    Esto permite capturar información del negocio y crear el tenant automáticamente
    cuando se complete el pago.
    """
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    # Generar slug si no se proporcionó. El nombre del negocio es la fuente del tenant.
    business_slug = body.business_slug or generate_slug_from_name(body.business_name)
    website = normalize_website_url(body.website)
    cart_line_items = body.line_items or []
    direct_price_id = (body.price_id or "").strip()

    # Validar que el plan sea válido
    canonical_plan = normalize_plan_key(body.plan)
    if canonical_plan not in {"starter_web", "ecommerce"}:
        raise HTTPException(400, "Plan inválido. Selecciona Starter Web o E-commerce.")

    # Verificar que el slug no esté ya en uso
    async with db_engine.begin() as conn:
        # Verificar en tenants existentes
        result = await conn.execute(
            text("SELECT slug FROM tenants WHERE slug = :slug"),
            {"slug": business_slug}
        )
        if result.fetchone():
            # Agregar un sufijo numérico
            base_slug = business_slug
            counter = 1
            while True:
                business_slug = f"{base_slug}-{counter}"
                result = await conn.execute(
                    text("SELECT slug FROM tenants WHERE slug = :slug"),
                    {"slug": business_slug}
                )
                if not result.fetchone():
                    break
                counter += 1

        # El correo es único a nivel de plataforma; evitar cobrar antes de detectar duplicados.
        result = await conn.execute(text("SELECT id FROM users WHERE email = :email"), {"email": body.email.strip().lower()})
        if result.fetchone():
            raise HTTPException(409, "Este correo ya tiene una cuenta. Inicia sesión o recupera tu contraseña.")

        # Verificar en pre-registros pendientes
        result = await conn.execute(
            text("SELECT business_slug FROM pre_registrations WHERE business_slug = :slug AND status = 'pending'"),
            {"slug": business_slug}
        )
        if result.fetchone():
            raise HTTPException(400, f"El slug '{business_slug}' ya está reservado")

        # Crear el pre-registro
        registration_id = str(uuid.uuid4())
        await conn.execute(
            text("""
                INSERT INTO pre_registrations
                (id, full_name, phone, email, business_name, business_slug,
                 whatsapp_number, website, plan, status)
                VALUES
                (:id, :full_name, :phone, :email, :business_name, :business_slug,
                 :whatsapp_number, :website, :plan, 'pending')
            """),
            {
                "id": registration_id,
                "full_name": body.full_name,
                "phone": body.phone,
                "email": body.email,
                "business_name": body.business_name,
                "business_slug": business_slug,
                "whatsapp_number": body.whatsapp_number,
                "website": website,
                "plan": canonical_plan or body.plan
            }
        )

    # Usar la cuenta de la plataforma directamente (sin Stripe Connect).
    # Si Stripe falla, liberar el slug reservado para que el cliente pueda reintentar.
    try:
        t = await fetch_tenant("acidia")
        if not t:
            raise HTTPException(503, "Tenant de procesamiento de pagos no configurado")

        line_items = []
        prices = _tenant_stripe_prices(t)
        if canonical_plan not in prices:
            prices = await ensure_platform_prices(t)
        line_items.append({"price": prices[canonical_plan], "quantity": 1})

        setup_amounts = {"starter_web": 200_000, "ecommerce": 300_000}
        settings = (t.get("settings") or {}).copy()
        setup_prices = settings.get("platform_setup_prices", {})
        setup_price_id = setup_prices.get(canonical_plan)
        try:
            setup_price = stripe.Price.retrieve(setup_price_id) if setup_price_id else None
            if (
                not setup_price
                or setup_price.unit_amount != setup_amounts[canonical_plan]
                or getattr(setup_price, "recurring", None)
            ):
                raise ValueError("setup price missing or stale")
        except Exception:
            setup_product = stripe.Product.create(name=f"AcidIA – Setup {canonical_plan}")
            setup_price = stripe.Price.create(
                product=setup_product.id,
                currency="mxn",
                unit_amount=setup_amounts[canonical_plan],
            )
            setup_price_id = setup_price.id
            setup_prices[canonical_plan] = setup_price_id
            await merge_tenant_settings("acidia", {"platform_setup_prices": setup_prices})
        line_items.append({"price": setup_price_id, "quantity": 1})

        line_items_summary = json.dumps(line_items)[:450]
        session = stripe.checkout.Session.create(
            mode="subscription",
            line_items=line_items,
            success_url=f"{SITE_URL}/bienvenida?session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{SITE_URL}/pago-cancelado?registration_id={registration_id}",
            customer_email=body.email,
            metadata={
                "registration_id": registration_id,
                "business_slug": business_slug,
                "plan": canonical_plan,
                "price_id": "",
                "line_items": line_items_summary,
                "plan_key": canonical_plan,
                "is_new_tenant": "true",
            },
        )

        async with db_engine.begin() as conn:
            await conn.execute(
                text("""
                    UPDATE pre_registrations
                    SET stripe_session_id = :session_id, updated_at = NOW()
                    WHERE id = :id
                """),
                {"session_id": session.id, "id": registration_id},
            )
    except Exception as exc:
        await mark_pre_registration_payment_issue(
            registration_id=registration_id,
            status="checkout_failed",
            reason=f"{type(exc).__name__}: {str(exc)[:250]}",
        )
        if isinstance(exc, HTTPException):
            raise
        log.exception("No se pudo crear la sesión de pago para el pre-registro %s", registration_id)
        raise HTTPException(502, "No se pudo iniciar el pago. Intenta nuevamente.") from exc

    log.info(f"Pre-registro creado: {registration_id} para {business_slug}")

    return PreRegistrationOut(
        registration_id=registration_id,
        business_slug=business_slug,
        checkout_url=session.url
    )


@app.post("/v1/pre-registration/payment-issue")
async def pre_registration_payment_issue(body: dict):
    registration_id = (body.get("registration_id") or "").strip()
    stripe_session_id = (body.get("stripe_session_id") or "").strip()
    status = (body.get("status") or "payment_failed").strip()
    reason = (body.get("reason") or "").strip()

    if status not in {"payment_failed", "cancelled", "expired"}:
        status = "payment_failed"

    ok = await mark_pre_registration_payment_issue(
        registration_id=registration_id,
        stripe_session_id=stripe_session_id,
        status=status,
        reason=reason
    )
    return {"ok": ok}


@app.post("/v1/admin/create-user-manual")
async def create_user_manual(body: UserCreateIn, request: Request):
    """
    Crea un tenant y usuario manualmente (para ventas fuera de la plataforma).
    Solo accesible por administradores (tenant acid-ia).
    """
    log.info(f"[create-user-manual] Request recibida: tenant={body.tenant}, email={body.email}")
    # Verificar autenticación y permisos de admin
    current = await require_user(request)
    log.info(f"[create-user-manual] Usuario autenticado: {current.get('email')} (tenant={current.get('tenant_slug')})")
    if not is_acidia_admin(current):
        log.warning(f"[create-user-manual] Acceso denegado para tenant={current.get('tenant_slug')}")
        raise HTTPException(403, "Forbidden: Solo administradores de Acid IA pueden crear usuarios manualmente")

    if not db_engine:
        raise HTTPException(503, "Database not configured")

    tenant_slug = body.tenant.strip().lower()
    email = body.email.strip().lower()
    canonical_plan = normalize_plan_key(body.plan_key)
    if not canonical_plan:
        raise HTTPException(400, "Plan inválido. Selecciona Starter Web o E-commerce.")
    temp_password = secrets.token_urlsafe(16)

    if not valid_slug(tenant_slug):
        raise HTTPException(400, "Tenant inválido. Usa solo letras minúsculas, números y guiones.")

    # Validar que el tenant no exista
    tenant_exists = await fetch_tenant(tenant_slug)
    if tenant_exists:
        log.warning(f"[create-user-manual] Tenant '{tenant_slug}' ya existe")
        raise HTTPException(400, f"El tenant '{tenant_slug}' ya existe")

    # Validar que el email no exista
    async with db_engine.begin() as conn:
        result = await conn.execute(
            text("SELECT id FROM users WHERE email = :email"),
            {"email": email}
        )
        if result.fetchone():
            raise HTTPException(400, f"El email '{email}' ya está registrado")

        # Crear el tenant
        await conn.execute(
            text("""
                INSERT INTO tenants (slug, name, settings)
                VALUES (:slug, :name, :settings)
            """),
            {
                "slug": tenant_slug,
                "name": tenant_slug.title(),
                "settings": json.dumps({"manual_creation": True, "plan_key": canonical_plan, "signup_source": "invitation", "onboarding_complete": False, "onboarding_step": 0})
            }
        )

        # Crear el usuario
        password_hash = hash_password(temp_password)
        result = await conn.execute(
            text("""
                INSERT INTO users (tenant_slug, email, password_hash, role, must_change_password)
                VALUES (:tenant_slug, :email, :password_hash, :role, TRUE)
                RETURNING id
            """),
            {
                "tenant_slug": tenant_slug,
                "email": email,
                "password_hash": password_hash,
                "role": "tenant_admin"
            }
        )
        user_id = result.fetchone()[0]

    log.info(f"Usuario manual creado: {email} para tenant {tenant_slug} por admin {current.get('email')}")

    # Enviar emails de notificación
    login_url = f"{SITE_URL}/login"
    
    # Email al nuevo usuario con sus credenciales
    _backend_url = os.getenv("BACKEND_URL", "https://widget-backend-1-pip5.onrender.com").rstrip("/")
    widget_snippet = f'&lt;script src="{_backend_url}/widget/loader.js" data-tenant="{tenant_slug}"&gt;&lt;/script&gt;'
    user_email_body = f"""
    <h2>Bienvenido a AcidIA</h2>
    <p>Tu cuenta ha sido creada exitosamente. Aquí están tus credenciales de acceso:</p>
    <p><strong>Email:</strong> {email}</p>
    <p><strong>Contraseña temporal:</strong> {temp_password}</p>
    <p><strong>Tenant:</strong> {tenant_slug}</p>
    <br>
    <p>Puedes iniciar sesión en: <a href="{login_url}">{login_url}</a></p>
    <br>
    <h3>Instalar el widget en tu sitio web</h3>
    <p>Copia y pega esta línea justo antes del cierre de la etiqueta <code>&lt;/body&gt;</code> en tu sitio web:</p>
    <div style="background:#f4f4f4;padding:12px 16px;border-radius:6px;font-family:monospace;font-size:13px;word-break:break-all;">
      {widget_snippet}
    </div>
    <br>
    <p><strong>Por seguridad, deberás cambiar esta contraseña antes de acceder a Acid Dash.</strong></p>
    <p>Paquete asignado: {get_plan_definition(canonical_plan)['name']}</p>
    <p>Saludos,<br>El equipo de Acid IA</p>
    """
    
    await send_email_notification(
        to_email=email,
        subject="Bienvenido a Acid IA - Tus credenciales de acceso",
        body=user_email_body
    )
    
    # Email al admin notificando la creación
    admin_email_body = f"""
    <h2>Nuevo usuario creado manualmente</h2>
    <p>Se ha creado un nuevo usuario en el sistema:</p>
    <p><strong>Email:</strong> {email}</p>
    <p><strong>Tenant:</strong> {tenant_slug}</p>
    <p><strong>User ID:</strong> {user_id}</p>
    <p><strong>Creado por:</strong> {current.get('email')}</p>
    <p><strong>Fecha:</strong> {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}</p>
    <br>
    <p>El usuario ha recibido sus credenciales por email.</p>
    """
    
    await send_email_notification(
        to_email=ADMIN_EMAIL,
        subject=f"Nuevo usuario creado: {email}",
        body=admin_email_body
    )


    return {
        "success": True,
        "tenant_slug": tenant_slug,
        "user_id": user_id,
        "email": email,
        "message": "Usuario y tenant creados exitosamente. El usuario puede ahora conectar sus integraciones."
    }


@app.get("/v1/admin/all-tenants")
async def admin_list_all_tenants(request: Request):
    """Lista todos los tenants con estado de integraciones. Solo acid-ia."""
    current = await require_user(request)
    if not is_acidia_admin(current):
        raise HTTPException(403, "Forbidden")
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    async with db_engine.connect() as conn:
        result = await conn.execute(text("""
            SELECT t.id, t.slug, t.name, t.whatsapp, t.settings, t.stripe_acct, t.created_at,
                   u.email AS owner_email
            FROM tenants t
            LEFT JOIN users u ON u.tenant_slug = t.slug AND u.role = 'tenant_admin'
            ORDER BY t.created_at DESC
        """))
        rows = result.mappings().all()

        tenants = []
        for row in rows:
            d = dict(row)
            settings = d.get("settings") or {}
            d["stripe_acct"] = d.get("stripe_acct") or settings.get("stripe_acct")
            fb_result = await conn.execute(
                text("SELECT COUNT(*) FROM facebook_pages WHERE tenant_slug = :slug"),
                {"slug": d["slug"]}
            )
            fb_count = fb_result.scalar()
            d["integrations"] = {
                "facebook": fb_count > 0,
                "stripe": bool(d.get("stripe_acct") or settings.get("stripe_acct")),
                "whatsapp": bool(settings.get("twilio_whatsapp_from") or d.get("whatsapp")),
                "catalog": bool(d.get("stripe_acct") or settings.get("stripe_acct") or (settings.get("shopify_domain") and (settings.get("shopify_admin_token") or settings.get("shopify_storefront_token")))),
                "google_calendar": bool(settings.get("google_calendar_enabled")),
            }
            d["bot_enabled"] = settings.get("bot_enabled", True)
            d["created_at"] = d["created_at"].isoformat() if d.get("created_at") else None
            tenants.append(d)

    return {"tenants": tenants}


@app.put("/v1/admin/tenants/{slug}/bot-toggle")
async def admin_toggle_tenant_bot(slug: str, request: Request):
    """Activa o desactiva el bot globalmente para un tenant. Solo acid-ia."""
    current = await require_user(request)
    if not is_acidia_admin(current):
        raise HTTPException(403, "Forbidden")
    if not db_engine:
        raise HTTPException(503, "Database not configured")

    async with db_engine.begin() as conn:
        row = (await conn.execute(
            text("SELECT settings FROM tenants WHERE slug = :slug"),
            {"slug": slug}
        )).first()
        if not row:
            raise HTTPException(404, "Tenant no encontrado")
        settings = dict(row._mapping).get("settings") or {}
        new_val = not settings.get("bot_enabled", True)
        settings["bot_enabled"] = new_val
        await conn.execute(
            text("UPDATE tenants SET settings = CAST(:s AS JSONB), updated_at = NOW() WHERE slug = :slug"),
            {"s": json.dumps(settings), "slug": slug}
        )
    log.info(f"[admin] bot_enabled={new_val} para tenant={slug} por {current.get('email')}")
    return {"slug": slug, "bot_enabled": new_val}


@app.delete("/v1/admin/tenants/{slug}")
async def admin_delete_tenant(slug: str, request: Request):
    """Elimina un tenant y su usuario. Solo acid-ia."""
    current = await require_user(request)
    if not is_acidia_admin(current):
        raise HTTPException(403, "Forbidden")
    if not db_engine:
        raise HTTPException(503, "Database not configured")
    if slug == "acid-ia":
        raise HTTPException(400, "No puedes eliminar el tenant principal")

    async with db_engine.begin() as conn:
        row = (await conn.execute(
            text("SELECT id FROM tenants WHERE slug = :slug"),
            {"slug": slug}
        )).first()
        if not row:
            raise HTTPException(404, "Tenant no encontrado")
        await conn.execute(text("DELETE FROM users WHERE tenant_slug = :slug"), {"slug": slug})
        await conn.execute(text("DELETE FROM tenants WHERE slug = :slug"), {"slug": slug})

    log.info(f"[admin] tenant={slug} eliminado por {current.get('email')}")
    return {"ok": True, "deleted": slug}


@app.post("/v1/admin/stripe/refresh-platform-prices")
async def admin_refresh_platform_prices(request: Request):
    """Recrea los precios de la plataforma en Stripe si el monto cambió. Devuelve los nuevos IDs."""
    current = await require_user(request)
    if not is_acidia_admin(current):
        raise HTTPException(403, "Forbidden")
    t = await fetch_tenant("acidia")
    if not t:
        raise HTTPException(404, "Tenant acidia no encontrado")
    prices = await ensure_platform_prices(t)
    return {"ok": True, "prices": prices}


@app.post("/v1/stripe/webhook")
async def stripe_webhook(request: Request):
    """Webhook de Stripe para manejar eventos de pagos y suscripciones."""
    if not STRIPE_WEBHOOK_SECRET:
        log.error("STRIPE_WEBHOOK_SECRET no configurado")
        raise HTTPException(500, "Server misconfiguration")

    raw = await request.body()
    sig = request.headers.get("stripe-signature", "")

    if not sig:
        log.warning("Webhook de Stripe sin stripe-signature header")
        raise HTTPException(403, "Missing signature")

    try:
        event = stripe.Webhook.construct_event(raw, sig, STRIPE_WEBHOOK_SECRET)
    except stripe.error.SignatureVerificationError as e:
        log.warning(f"❌ Firma de Stripe inválida: {e}")
        raise HTTPException(403, "Invalid signature")
    except Exception as e:
        log.error(f"Error procesando webhook de Stripe: {e}")
        return Response(f"Webhook error: {e}", status_code=400)

    acct = event.get("account")  # acct_XXXX de la cuenta conectada
    tenant_slug = await find_tenant_by_acct(acct) or "public"
    etype = event["type"]
    data = event["data"]["object"]

    async def finalize_appointment_payment(checkout: dict) -> None:
        metadata = checkout.get("metadata", {}) or {}
        hold_event_id = str(metadata.get("appointment_hold_event_id") or "").strip()
        if not hold_event_id:
            return
        appointment_tenant = await fetch_tenant(str(metadata.get("tenant") or tenant_slug))
        confirmed = await update_google_calendar_event(appointment_tenant, hold_event_id)
        if confirmed:
            asyncio.create_task(store_event(tenant_slug, str(checkout.get("id") or "stripe"), "appointment_paid_and_confirmed", {
                "product_id": metadata.get("product_id"), "appointment_type": metadata.get("appointment_type"), "calendar_event_id": hold_event_id,
            }))
            return
        payment_intent = checkout.get("payment_intent")
        if payment_intent and acct:
            try:
                stripe.Refund.create(
                    payment_intent=payment_intent,
                    stripe_account=acct,
                    reason="requested_by_customer",
                    idempotency_key=f"appointment-expired-{checkout.get('id') or hold_event_id}",
                )
            except Exception as refund_error:
                log.exception("Could not refund expired appointment payment: %s", refund_error)
        asyncio.create_task(store_event(tenant_slug, str(checkout.get("id") or "stripe"), "appointment_hold_expired_after_payment", {
            "product_id": metadata.get("product_id"), "calendar_event_id": hold_event_id,
        }))

    # Ejemplos mínimos de manejo:
    if etype == "checkout.session.completed":
        sub_id = data.get("subscription")
        cust_id = data.get("customer")
        sid = data.get("id")
        metadata = data.get("metadata", {})

        # Verificar si es un nuevo tenant (viene de pre-registro)
        if metadata.get("is_new_tenant") == "true":
            registration_id = metadata.get("registration_id")
            business_slug = metadata.get("business_slug")
            plan = metadata.get("plan")

            log.info(f"Procesando nuevo tenant desde checkout: {business_slug} (reg: {registration_id})")

            # Procesar el nuevo tenant de forma asíncrona
            if data.get("payment_status") in {"paid", "no_payment_required"}:
                await process_new_tenant_from_payment(
                    registration_id=registration_id,
                    business_slug=business_slug,
                    plan=plan,
                    stripe_session_id=sid,
                    stripe_customer_id=cust_id,
                    stripe_subscription_id=sub_id
                )
            else:
                log.info(f"Checkout aún no pagado; esperando confirmación asíncrona: {sid}")
        else:
            # Checkout normal (no es un nuevo tenant)
            if metadata.get("appointment_hold_event_id") and data.get("payment_status") in {"paid", "no_payment_required"}:
                await finalize_appointment_payment(data)
            asyncio.create_task(store_event(tenant_slug, sid or "stripe", "stripe_checkout_completed",
                                            {"subscription": sub_id, "customer": cust_id}))

    elif etype == "checkout.session.async_payment_succeeded":
        metadata = data.get("metadata", {}) or {}
        if metadata.get("is_new_tenant") == "true":
            await process_new_tenant_from_payment(
                registration_id=metadata.get("registration_id"),
                business_slug=metadata.get("business_slug"),
                plan=metadata.get("plan_key") or metadata.get("plan"),
                stripe_session_id=data.get("id"),
                stripe_customer_id=data.get("customer"),
                stripe_subscription_id=data.get("subscription"),
            )
        elif metadata.get("appointment_hold_event_id"):
            await finalize_appointment_payment(data)
    elif etype == "invoice.paid":
        asyncio.create_task(store_event(tenant_slug, "stripe", "stripe_invoice_paid",
                                        {"invoice": data.get("id")}))
    elif etype == "checkout.session.expired":
        metadata = data.get("metadata", {}) or {}
        if metadata.get("appointment_hold_event_id"):
            appointment_tenant = await fetch_tenant(str(metadata.get("tenant") or tenant_slug))
            await update_google_calendar_event(appointment_tenant, str(metadata["appointment_hold_event_id"]), delete=True)
        if metadata.get("is_new_tenant") == "true":
            asyncio.create_task(mark_pre_registration_payment_issue(
                registration_id=metadata.get("registration_id"),
                stripe_session_id=data.get("id"),
                status="expired",
                reason="checkout.session.expired"
            ))
        else:
            asyncio.create_task(store_event(tenant_slug, data.get("id") or "stripe", "stripe_checkout_expired",
                                            {"customer": data.get("customer")}))
    elif etype == "checkout.session.async_payment_failed":
        metadata = data.get("metadata", {}) or {}
        if metadata.get("appointment_hold_event_id"):
            appointment_tenant = await fetch_tenant(str(metadata.get("tenant") or tenant_slug))
            await update_google_calendar_event(appointment_tenant, str(metadata["appointment_hold_event_id"]), delete=True)
    elif etype == "invoice.payment_failed":
        sub_id = data.get("subscription")
        asyncio.create_task(store_event(tenant_slug, "stripe", "stripe_invoice_payment_failed",
                                        {"invoice": data.get("id"), "subscription": sub_id}))
    elif etype.startswith("customer.subscription."):
        asyncio.create_task(store_event(tenant_slug, "stripe", etype.replace(".", "_"),
                                        {"subscription": data.get("id")}))

    return {"ok": True}


@app.post("/v1/stripe/checkout/by-item")
async def stripe_checkout_by_item(body: CheckoutItemIn, tenant: str = Query(...)):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    t = await fetch_tenant(tenant)
    if not t:
        raise HTTPException(404, "Tenant no encontrado")

    price_id = (body.price_id or "").strip()
    product_id = (body.product_id or "").strip()
    qty = max(1, int(body.quantity or 1))
    mode = (body.mode or None)

    if not price_id and not product_id:
        raise HTTPException(400, "Debes enviar price_id o product_id")

    session = await _create_checkout_for_any(
        t, price_id=price_id, product_id=product_id, qty=qty, mode=mode
    )
    return session


# Endpoint público para crear checkout session desde el frontend (acidia.app)
@app.post("/api/create-checkout-session")
async def create_checkout_session_public(body: dict):
    """
    Endpoint público para crear sesiones de Stripe desde el frontend de AcidIA.
    Espera: { lineItems: [{ price: string, quantity: number }, ...] }
    """
    line_items = body.get("lineItems", [])
    if not line_items or not isinstance(line_items, list):
        raise HTTPException(400, "lineItems debe ser un array con al menos un item")

    # Por defecto usar tenant "acidia" (tu cuenta principal)
    tenant_slug = "acidia"
    t = await fetch_tenant(tenant_slug)
    if not t:
        raise HTTPException(404, f"Tenant {tenant_slug} no encontrado")

    # Preparar line_items para Stripe
    stripe_line_items = []
    for item in line_items:
        price = item.get("price", "").strip()
        quantity = max(1, int(item.get("quantity", 1)))
        if not price:
            continue
        stripe_line_items.append({"price": price, "quantity": quantity})

    if not stripe_line_items:
        raise HTTPException(400, "No hay items válidos en lineItems")

    # Crear sesión de checkout
    # Para acidia, usamos la cuenta de Stripe principal (sin Connect)
    try:
        # Check if tenant has stripe_account configured (for Connect)
        acct = _tenant_stripe_acct(t)

        # Build session params
        session_params = {
            "mode": "subscription",
            "line_items": stripe_line_items,
            "success_url": f"{SITE_URL}/?checkout=success&session_id={{CHECKOUT_SESSION_ID}}",
            "cancel_url": f"{SITE_URL}/?checkout=cancelled",
            "metadata": {"tenant": tenant_slug},
        }

        # Only add stripe_account if configured (for Connect)
        if acct:
            session_params["stripe_account"] = acct

        session = stripe.checkout.Session.create(**session_params)
        return {"id": session.id, "url": session.url}
    except stripe.error.StripeError as e:
        log.error(f"Stripe error: {e}")
        raise HTTPException(400, f"Error creando sesión: {str(e)}")


@app.get("/v1/catalog")
async def get_catalog(tenant: str = Query(...)):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    t = await fetch_tenant(tenant)
    if not t:
        raise HTTPException(404, "Tenant no encontrado")
    items = await fetch_catalog_for_tenant(t)
    for it in items:
        it["can_checkout"] = bool((it.get("price_id") or it.get("product_id")))
    return {"count": len(items), "items": items[:200]}

#checkout para whatsapp 

@app.post("/v1/stripe/checkout/send-wa")
async def stripe_checkout_send_whatsapp(body: SendWaCheckoutIn, tenant: str = Query(...)):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    t = await fetch_tenant(tenant)
    if not t:
        raise HTTPException(404, "Tenant no encontrado")

    # 1) Crear checkout
    session = None
    if body.plan:
        # Reusa tu endpoint/función by-plan si quieres; aquí lo hacemos directo:
        prices = _tenant_stripe_prices(t)
        if body.plan not in prices:
            _ = await ensure_prices_for_tenant(t)
            prices = _tenant_stripe_prices(t)
        price_id = prices[body.plan]
        session = await _create_checkout_for_any(t, price_id=price_id, qty=body.quantity, mode="subscription")
    else:
        session = await _create_checkout_for_any(
            t,
            price_id=(body.price_id or None),
            product_id=(body.product_id or None),
            qty=body.quantity,
            mode=body.mode or None
        )

    url = session["url"]
    # 2) Enviar por WhatsApp
    to = body.to
    if not is_phone(to):
        raise HTTPException(400, "El campo 'to' debe ser un teléfono válido con lada")
    to_e164 = norm_phone(to)
    txt = f"Hola 👋 Aquí tienes tu enlace de pago seguro: {url}\n\nSi necesitas ayuda, responde este WhatsApp."
    try:
        await twilio_send_whatsapp(tenant, to_e164, txt, category="utility")
    except Exception as e:
        log.error(f"WA send error: {e}")
        raise HTTPException(502, "No se pudo enviar el WhatsApp")

    return {"ok": True, "checkout": session, "to": to_e164}

#qr checkout por whatsapp
@app.post("/v1/stripe/checkout/qr")
async def stripe_checkout_qr(body: CheckoutQrIn, tenant: str = Query(...)):
    if tenant and not valid_slug(tenant):
        raise HTTPException(400, "Invalid tenant")
    t = await fetch_tenant(tenant)
    if not t:
        raise HTTPException(404, "Tenant no encontrado")

    if body.plan:
        prices = _tenant_stripe_prices(t)
        if body.plan not in prices:
            _ = await ensure_prices_for_tenant(t)
            prices = _tenant_stripe_prices(t)
        price_id = prices[body.plan]
        session = await _create_checkout_for_any(t, price_id=price_id, qty=body.quantity, mode="subscription")
    else:
        session = await _create_checkout_for_any(
            t,
            price_id=(body.price_id or None),
            product_id=(body.product_id or None),
            qty=body.quantity,
            mode=body.mode or None
        )

    url = session["url"]

    qr = qrcode.QRCode(box_size=8, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")

    buf = BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    headers = {"Cache-Control": "no-store"}
    return StreamingResponse(buf, media_type="image/png", headers=headers)
