"""Reservas semanales: convertir cada serie en reservas normales, una por semana.

Una serie (src/db/recurrences.py) es «este turno, cada <día> a las <hora>». El programador llama a
materialize() cada minuto: para cada semana cuyo turno empieza en los próximos HORIZON días y que
aún no ha abierto, crea un job normal en modo «reservar» que se lanza en la apertura (inicio − 49 h)
como cualquier otra reserva planificada. Así cada semana pasa por las mismas comprobaciones:
sesión, que el turno exista ese día (si no, festivo o cambio de horario: se avisa y se salta),
plazas al pulsar, carrito y pago; si no hay plaza y la serie lo pide, se vigila el turno.

Nunca se crea una reserva para un turno que ya ha abierto: la serie solo actúa en aperturas futuras,
de modo que crearla no reserva nada en el momento (eso lo hace el job del turno elegido, si se pidió).
"""

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from src.config import Settings
from src.core import slots as core_slots
from src.core.booking import PREPARE_BEFORE, planned_message
from src.db import jobs as jobs_repo
from src.db import recurrences as recurrences_repo
from src.db.recurrences import Recurrence

# Con cuánta antelación se crea el job de cada semana (lo mismo que se ve en «Reservar»)
HORIZON = timedelta(days=core_slots.WEEK_DAYS)


@dataclass(frozen=True)
class Projected:
    """Un turno futuro de una serie que aún no tiene job (se creará solo)."""

    recurrence: Recurrence
    slot_at: datetime  # en la zona de la app


def occurrences(rule: Recurrence, first: date, last: date, settings: Settings) -> list[datetime]:
    """Inicios de la serie entre esos días (ambos incluidos), en la zona de la app."""
    day = first + timedelta(days=(rule.weekday - first.weekday()) % 7)
    found = []
    while day <= last:
        found.append(core_slots.slot_start(day, rule.time, settings.zone))
        day += timedelta(days=7)
    return found


def _opens_in_future(start: datetime, now: datetime) -> bool:
    return now < core_slots.opening_time(start) - PREPARE_BEFORE


def _covered(conn: sqlite3.Connection, rule: Recurrence, start: datetime) -> bool:
    """¿Ese turno ya tiene job? De la serie (aunque se cancelara) o del perfil (activo o reservado)."""
    return jobs_repo.recurrence_has_job(conn, rule.id, start) or jobs_repo.find_taken_slot(
        conn, rule.profile_id, rule.center_id, rule.offer, start, rule.activity
    ) is not None


def materialize(conn: sqlite3.Connection, settings: Settings, now: datetime) -> list[int]:
    """Crea los jobs de las próximas semanas que falten. Devuelve sus ids."""
    created = []
    for rule in recurrences_repo.list_active(conn):
        for start in occurrences(rule, now.date(), (now + HORIZON).date(), settings):
            if start > now + HORIZON or not _opens_in_future(start, now) or _covered(conn, rule, start):
                continue
            job_id = jobs_repo.create_job(
                conn,
                profile_id=rule.profile_id,
                center_id=rule.center_id,
                center=rule.center,
                activity=rule.activity,
                offer=rule.offer,
                slot_at=start,
                mode="reservar",
                on_free=None,
                fallback_watch=rule.fallback_watch,
                recurrence_id=rule.id,
            )
            jobs_repo.set_status(conn, job_id, "esperando_apertura",
                                 planned_message(settings, jobs_repo.get_job(conn, job_id)))
            jobs_repo.add_attempt(conn, job_id, "semanal", "ok", f"creada por la reserva semanal #{rule.id}")
            created.append(job_id)
    if created:
        conn.commit()
    return created


def projected(
    conn: sqlite3.Connection, settings: Settings, profile_id: int, first: date, last: date, now: datetime
) -> list[Projected]:
    """Turnos futuros de las series del perfil entre esos días que aún no tienen job (para el calendario)."""
    found = []
    for rule in recurrences_repo.list_active(conn, profile_id):
        for start in occurrences(rule, first, last, settings):
            if _opens_in_future(start, now) and not _covered(conn, rule, start):
                found.append(Projected(rule, start))
    return sorted(found, key=lambda p: p.slot_at)
