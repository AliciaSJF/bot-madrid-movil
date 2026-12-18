"""Reservas semanales: el mismo turno (día de la semana + hora de Madrid) todas las semanas."""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, time

from src.offers import Offer

WEEKDAYS_LONG = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


@dataclass(frozen=True)
class Recurrence:
    id: int
    profile_id: int
    center_id: int
    center: str
    activity: str
    offer: Offer
    weekday: int  # 0 = lunes
    time: time  # hora de Madrid
    fallback_watch: bool
    active: bool

    @property
    def label(self) -> str:
        """«cada martes a las 19:00»."""
        return f"cada {WEEKDAYS_LONG[self.weekday]} a las {self.time:%H:%M}"


def _from_row(row: sqlite3.Row) -> Recurrence:
    return Recurrence(
        id=row["id"],
        profile_id=row["profile_id"],
        center_id=row["center_id"],
        center=row["center"],
        activity=row["activity"],
        offer=Offer.parse(row["offer"]),
        weekday=row["weekday"],
        time=time.fromisoformat(row["time"]),
        fallback_watch=bool(row["fallback_watch"]),
        active=bool(row["active"]),
    )


def create(
    conn: sqlite3.Connection,
    profile_id: int,
    center_id: int,
    center: str,
    activity: str,
    offer: Offer,
    weekday: int,
    at: time,
    fallback_watch: bool = True,
) -> int:
    if not 0 <= weekday <= 6:
        raise ValueError("weekday fuera de rango")
    now = datetime.now(UTC).isoformat()
    cur = conn.execute(
        "INSERT INTO recurrences (profile_id, center_id, center, activity, offer, weekday, time, fallback_watch, "
        "active, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
        (profile_id, center_id, center, activity, offer.key, weekday, f"{at:%H:%M}", int(fallback_watch), now, now),
    )
    return cur.lastrowid


def get(conn: sqlite3.Connection, recurrence_id: int) -> Recurrence | None:
    row = conn.execute("SELECT * FROM recurrences WHERE id = ?", (recurrence_id,)).fetchone()
    return _from_row(row) if row else None


def find_active(
    conn: sqlite3.Connection, profile_id: int, center_id: int, offer: Offer, activity: str, weekday: int, at: time
) -> Recurrence | None:
    """La serie activa del perfil para ese turno semanal (para no crearla dos veces)."""
    row = conn.execute(
        "SELECT * FROM recurrences WHERE profile_id = ? AND center_id = ? AND offer = ? AND activity = ? "
        "AND weekday = ? AND time = ? AND active = 1 ORDER BY id LIMIT 1",
        (profile_id, center_id, offer.key, activity, weekday, f"{at:%H:%M}"),
    ).fetchone()
    return _from_row(row) if row else None


def list_active(conn: sqlite3.Connection, profile_id: int | None = None) -> list[Recurrence]:
    """Series activas (de un perfil o de todos), por día de la semana y hora."""
    query = "SELECT * FROM recurrences WHERE active = 1"
    params: tuple = ()
    if profile_id is not None:
        query += " AND profile_id = ?"
        params = (profile_id,)
    rows = conn.execute(query + " ORDER BY weekday, time, id", params).fetchall()
    return [_from_row(r) for r in rows]


def stop(conn: sqlite3.Connection, recurrence_id: int, profile_id: int) -> bool:
    """Deja de repetir (solo si es de ese perfil). Los jobs ya creados siguen como estaban."""
    cur = conn.execute(
        "UPDATE recurrences SET active = 0, updated_at = ? WHERE id = ? AND profile_id = ? AND active = 1",
        (datetime.now(UTC).isoformat(), recurrence_id, profile_id),
    )
    return cur.rowcount == 1
