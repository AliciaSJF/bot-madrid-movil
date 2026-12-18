"""Pantalla "Mis reservas": lista (filtros, orden por cercanía, cancelar, anular y eliminar) y calendario.

    /reservas                         lista
    /reservas/calendario?mes=…&dia=…  mes con lo programado, lo reservado y lo que crearán las series
    /reservas/semanal/{id}/parar        dejar de repetir una reserva semanal
    /reservas/semanal/{id}/saltar       no reservar una semana concreta de la serie
"""

import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import Response

from src.api.deps import CurrentProfile, HouseConn, SettingsDep, redirect
from src.api.templating import STATUS_TONES, flash, render
from src.core import booking as core_booking
from src.core import cancel as core_cancel
from src.core import recurring as core_recurring
from src.db import jobs as jobs_repo
from src.db import recurrences as recurrences_repo

router = APIRouter(prefix="/reservas")


@router.get("")
def list_jobs(
    request: Request,
    conn: HouseConn,
    profile: CurrentProfile,
    settings: SettingsDep,
    filtro: Annotated[str, Query()] = jobs_repo.DEFAULT_FILTER,
) -> Response:
    if filtro not in jobs_repo.FILTERS:
        filtro = jobs_repo.DEFAULT_FILTER
    now = datetime.now(settings.zone)
    everything = jobs_repo.list_jobs(conn, profile.id)
    shown = [j for j in everything if jobs_repo.matches_filter(j, filtro, now)]
    upcoming, past = jobs_repo.split_by_date(shown, now)
    return render(
        request,
        "jobs.html",
        profile=profile,
        nav="reservas",
        filters=jobs_repo.FILTERS,
        current_filter=filtro,
        counts={name: sum(jobs_repo.matches_filter(j, name, now) for j in everything) for name in jobs_repo.FILTERS},
        upcoming=upcoming,
        past=past,
        cancellable={j.id for j in shown if core_cancel.can_cancel(j, now)},
        deletable={j.id for j in shown if jobs_repo.is_deletable(j)},
        live=any(_running_now(settings, j, now) for j in shown),
        weekly_by_id={r.id: r for r in recurrences_repo.list_active(conn, profile.id)},
    )


def _running_now(settings, job: jobs_repo.Job, now: datetime) -> bool:
    """¿Está reservando ahora (o a punto)? Entonces la lista se refresca sola hasta ver el resultado."""
    if job.status in ("reservando", "plaza_liberada"):
        return True
    return job.mode == "reservar" and job.status in ("pendiente", "esperando_apertura")         and core_booking.opening_of(settings, job) - core_booking.PREPARE_BEFORE <= now


def _back(filtro: str, volver: str = "") -> str:
    if volver.startswith("/reservas/calendario"):
        return volver
    return f"/reservas?filtro={filtro}" if filtro in jobs_repo.FILTERS else "/reservas"


@router.post("/{job_id}/cancelar")
def cancel(
    request: Request, conn: HouseConn, profile: CurrentProfile, job_id: int, filtro: str = "", volver: str = ""
) -> Response:
    """Quita una programación que aún no se ha ejecutado (no toca el portal)."""
    job = jobs_repo.get_job(conn, job_id)
    if jobs_repo.cancel_job(conn, job_id, profile.id):
        conn.commit()
        weekly = " Solo esta semana: la reserva semanal sigue." if job and job.recurrence_id else ""
        flash(request, f"Programación cancelada.{weekly}")
    return redirect(_back(filtro, volver))


@router.post("/{job_id}/anular")
def annul(
    request: Request, conn: HouseConn, profile: CurrentProfile, settings: SettingsDep, job_id: int, filtro: str = ""
) -> Response:
    """Anula en el portal una reserva ya conseguida. Síncrono: abre el navegador (20–40 s)."""
    outcome = core_cancel.cancel_booking(conn, settings, job_id, profile.id)
    flash(request, outcome.message)
    return redirect(_back(filtro))


@router.post("/{job_id}/eliminar")
def delete(request: Request, conn: HouseConn, profile: CurrentProfile, job_id: int, filtro: str = "") -> Response:
    """Borra de la lista una programación terminada (fallidas, canceladas…). No toca el portal."""
    if jobs_repo.delete_job(conn, job_id, profile.id):
        conn.commit()
        flash(request, "Eliminada de la lista.")
    else:
        flash(request, "Esa programación no se puede eliminar (está en marcha o es una reserva conseguida).")
    return redirect(_back(filtro))



# --- calendario ------------------------------------------------------------------------

# En el calendario no se ve lo que se quitó a mano
HIDDEN_IN_CALENDAR = ("cancelado", "anulado")


@dataclass(frozen=True)
class CalendarEntry:
    at: datetime  # en la zona de la app
    tone: str  # ok | danger | warn | muted | accent (franja y punto)
    job: jobs_repo.Job | None = None
    projected: core_recurring.Projected | None = None

    @property
    def title(self) -> str:
        return (self.job or self.projected.recurrence).offer.title


@dataclass(frozen=True)
class CalendarDay:
    day: date
    in_month: bool
    entries: list[CalendarEntry]


def month_grid(first: date) -> list[date]:
    """Días que se pintan para ese mes: semanas completas de lunes a domingo."""
    start = first - timedelta(days=first.weekday())
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    end = last + timedelta(days=6 - last.weekday())
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def _parse_month(value: str, today: date) -> date:
    try:
        year, month = (int(x) for x in value.split("-"))
        return date(year, month, 1)
    except ValueError:
        return today.replace(day=1)


def _shift_month(first: date, months: int) -> date:
    index = first.year * 12 + first.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def calendar_entries(conn, settings, profile_id: int, first: date, last: date, now: datetime) -> list[CalendarEntry]:
    entries = []
    for job in jobs_repo.list_jobs(conn, profile_id):
        at = job.slot_at.astimezone(settings.zone)
        if first <= at.date() <= last and job.status not in HIDDEN_IN_CALENDAR:
            entries.append(CalendarEntry(at, STATUS_TONES.get(job.status, "accent"), job=job))
    for item in core_recurring.projected(conn, settings, profile_id, first, last, now):
        entries.append(CalendarEntry(item.slot_at, "muted", projected=item))
    return sorted(entries, key=lambda e: (e.at, e.job.id if e.job else 0))


@router.get("/calendario")
def calendar_view(
    request: Request,
    conn: HouseConn,
    profile: CurrentProfile,
    settings: SettingsDep,
    mes: Annotated[str, Query()] = "",
    dia: Annotated[date | None, Query()] = None,
) -> Response:
    now = datetime.now(settings.zone)
    today = now.date()
    first = _parse_month(mes, today) if mes else (dia or today).replace(day=1)
    grid = month_grid(first)
    entries = calendar_entries(conn, settings, profile.id, grid[0], grid[-1], now)
    by_day: dict[date, list[CalendarEntry]] = {}
    for entry in entries:
        by_day.setdefault(entry.at.date(), []).append(entry)
    days = [CalendarDay(d, d.month == first.month, by_day.get(d, [])) for d in grid]

    if dia is None or (dia.year, dia.month) != (first.year, first.month):
        # Hoy si se ve este mes; si no, el primer día del mes con algo (o el 1)
        busy = [d for d in sorted(by_day) if (d.year, d.month) == (first.year, first.month)]
        dia = today if (today.year, today.month) == (first.year, first.month) else (busy[0] if busy else first)
    month_key = f"{first:%Y-%m}"
    weekly = recurrences_repo.list_active(conn, profile.id)
    return render(
        request,
        "calendar.html",
        profile=profile,
        nav="reservas",
        first=first,
        month_key=month_key,
        prev_month=f"{_shift_month(first, -1):%Y-%m}",
        next_month=f"{_shift_month(first, 1):%Y-%m}",
        weeks=[days[i:i + 7] for i in range(0, len(days), 7)],
        today=today,
        selected=dia,
        selected_entries=by_day.get(dia, []),
        here=f"/reservas/calendario?mes={month_key}&dia={dia.isoformat()}",
        cancellable={e.job.id for e in by_day.get(dia, []) if e.job and core_cancel.can_cancel(e.job, now)},
        weekly=weekly,
        weekly_by_id={r.id: r for r in weekly},
    )


@router.post("/semanal/{recurrence_id}/parar")
def stop_weekly(request: Request, conn: HouseConn, profile: CurrentProfile, recurrence_id: int,
                volver: Annotated[str, Form()] = "") -> Response:
    """Deja de crear reservas nuevas. La de esta semana, si ya estaba planificada, sigue (se cancela aparte)."""
    rule = recurrences_repo.get(conn, recurrence_id)
    if rule is not None and recurrences_repo.stop(conn, recurrence_id, profile.id):
        conn.commit()
        flash(request, f"Ya no se repite {rule.label}. Lo que ya estaba planificado sigue: cancélalo si no lo quieres.")
    return redirect(_back("", volver) if volver else "/reservas/calendario")


@router.post("/semanal/{recurrence_id}/saltar")
def skip_week(
    request: Request,
    conn: HouseConn,
    profile: CurrentProfile,
    settings: SettingsDep,
    recurrence_id: int,
    dia: Annotated[date, Form()],
    volver: Annotated[str, Form()] = "",
) -> Response:
    """Esa semana no se reserva: se guarda como programación cancelada para que la serie la salte."""
    rule = recurrences_repo.get(conn, recurrence_id)
    if rule is None or rule.profile_id != profile.id or not rule.active or dia.weekday() != rule.weekday:
        return redirect("/reservas/calendario")
    start = datetime.combine(dia, rule.time, tzinfo=settings.zone)
    if start > datetime.now(settings.zone) and not jobs_repo.recurrence_has_job(conn, rule.id, start):
        job_id = jobs_repo.create_job(conn, profile.id, rule.center_id, rule.center, rule.activity, rule.offer, start,
                                      "reservar", None, fallback_watch=rule.fallback_watch, recurrence_id=rule.id)
        jobs_repo.set_status(conn, job_id, "cancelado", "Saltada: esa semana no se reserva.")
        conn.commit()
        flash(request, "Esa semana no se reservará.")
    return redirect(_back("", volver))
