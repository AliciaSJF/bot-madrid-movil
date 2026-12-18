"""Plantillas Jinja: filtros, variables globales y render() con el mensaje flash."""

import hashlib
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

from fastapi import Request
from fastapi.responses import Response
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context

from src.db import jobs as jobs_repo
from src.offers import SECTION_LABELS

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"

WEEKDAYS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
WEEKDAYS_LONG = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MONTHS_LONG = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
               "noviembre", "diciembre"]
MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]

templates = Jinja2Templates(directory=BASE_DIR / "templates")

# Color de la franja de cada reserva en «Mis reservas» y del punto en el calendario (por defecto, el de
# acento: en curso)
STATUS_TONES = {"reservado": "ok", "avisado": "ok", "prueba_ok": "ok", "fallido": "danger", "expirado": "danger",
                "revisar": "warn", "cancelado": "muted", "anulado": "muted"}


@pass_context
def format_slot(context, dt: datetime) -> str:
    """UTC de la BD → «jue 1 oct · 19:00» en la zona de la app."""
    zone = context["request"].app.state.settings.zone
    local = dt.astimezone(zone)
    return f"{WEEKDAYS[local.weekday()]} {local.day} {MONTHS[local.month - 1]} · {local:%H:%M}"


def weekday_short(d: date) -> str:
    return WEEKDAYS[d.weekday()]


def day_month(d: date) -> str:
    return f"{d.day} {MONTHS[d.month - 1]}"


def long_day(d: date) -> str:
    """«martes 15 de diciembre»."""
    return f"{WEEKDAYS_LONG[d.weekday()]} {d.day} de {MONTHS_LONG[d.month - 1]}"


def month_year(d: date) -> str:
    """«diciembre 2026»."""
    return f"{MONTHS_LONG[d.month - 1]} {d.year}"


def time_until(moment: datetime) -> str:
    """Cuánto falta, corto: «en 1 d 3 h», «en 2 h 10 min», «en 5 min»."""
    minutes = int((moment - datetime.now(moment.tzinfo)).total_seconds() // 60)
    if minutes <= 0:
        return "ya"
    days, rest = divmod(minutes, 24 * 60)
    hours, mins = divmod(rest, 60)
    if days:
        return f"en {days} d {hours} h" if hours else f"en {days} d"
    if hours:
        return f"en {hours} h {mins} min" if mins else f"en {hours} h"
    return f"en {mins} min"


def activity_label(activity: str) -> str:
    """«Nado libre · Calle central» → «Calle central»; si no hay subtítulo, el nombre tal cual."""
    return activity.split(" · ", 1)[-1]


@lru_cache(maxsize=64)
def _static_hash(path: str, mtime_ns: int) -> str:
    return hashlib.sha256((STATIC_DIR / path).read_bytes()).hexdigest()[:10]


def static_url(path: str) -> str:
    """«/static/style.css?v=<hash>»: si el archivo cambia, cambia la URL y el móvil no usa la copia vieja de su caché."""
    try:
        return f"/static/{path}?v={_static_hash(path, (STATIC_DIR / path).stat().st_mtime_ns)}"
    except OSError:
        return f"/static/{path}"


templates.env.filters["slot"] = format_slot
templates.env.filters["activity"] = activity_label
templates.env.filters["weekday"] = weekday_short
templates.env.filters["day_month"] = day_month
templates.env.filters["long_day"] = long_day
templates.env.filters["until"] = time_until
templates.env.filters["month_year"] = month_year
templates.env.globals.update(
    static_url=static_url,
    SECTION_LABELS=SECTION_LABELS,
    MODES=jobs_repo.MODES,
    ON_FREE=jobs_repo.ON_FREE,
    STATUS_LABELS=jobs_repo.STATUS_LABELS,
    STATUS_TONES=STATUS_TONES,
)


def flash(request: Request, message: str) -> None:
    """Mensaje que se muestra una sola vez en la siguiente pantalla."""
    request.session["flash"] = message


def render(request: Request, name: str, status_code: int = 200, **context) -> Response:
    context.setdefault("flash", request.session.pop("flash", None))
    return templates.TemplateResponse(request, name, context, status_code=status_code)
