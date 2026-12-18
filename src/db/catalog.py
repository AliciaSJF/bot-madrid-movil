"""Catálogo de cada centro (qué se puede reservar) y atajos de cada perfil."""

import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime

from src.offers import Offer


def replace_catalog(conn: sqlite3.Connection, center_id: int, offers: Iterable[Offer], fetched_at: datetime) -> int:
    """Sustituye el catálogo del centro por el recién leído (en el orden del portal)."""
    rows = list(dict.fromkeys(offers))
    conn.execute("DELETE FROM catalog WHERE center_id = ?", (center_id,))
    conn.executemany(
        "INSERT INTO catalog (center_id, offer, position) VALUES (?, ?, ?)",
        [(center_id, offer.key, i) for i, offer in enumerate(rows)],
    )
    conn.execute(
        "INSERT INTO catalog_fetches (center_id, fetched_at) VALUES (?, ?) "
        "ON CONFLICT(center_id) DO UPDATE SET fetched_at = excluded.fetched_at",
        (center_id, fetched_at.astimezone(UTC).isoformat()),
    )
    return len(rows)


def list_catalog(conn: sqlite3.Connection, center_id: int) -> list[Offer]:
    rows = conn.execute("SELECT offer FROM catalog WHERE center_id = ? ORDER BY position", (center_id,)).fetchall()
    return [Offer.parse(r["offer"]) for r in rows]


def has_offer(conn: sqlite3.Connection, center_id: int, offer: Offer) -> bool:
    row = conn.execute("SELECT 1 FROM catalog WHERE center_id = ? AND offer = ?", (center_id, offer.key)).fetchone()
    return row is not None


def fetched_at(conn: sqlite3.Connection, center_id: int) -> datetime | None:
    row = conn.execute("SELECT fetched_at FROM catalog_fetches WHERE center_id = ?", (center_id,)).fetchone()
    return datetime.fromisoformat(row["fetched_at"]) if row else None


# --- atajos ------------------------------------------------------------------------

def list_shortcuts(conn: sqlite3.Connection, profile_id: int, center_id: int | None = None) -> list[tuple[int, Offer]]:
    """(centro, oferta) de los atajos del perfil, en el orden en que se añadieron."""
    query = "SELECT center_id, offer FROM shortcuts WHERE profile_id = ?"
    params: tuple = (profile_id,)
    if center_id is not None:
        query += " AND center_id = ?"
        params = (profile_id, center_id)
    rows = conn.execute(query + " ORDER BY created_at, offer", params).fetchall()
    return [(r["center_id"], Offer.parse(r["offer"])) for r in rows]


def set_shortcut(conn: sqlite3.Connection, profile_id: int, center_id: int, offer: Offer, on: bool) -> None:
    if on:
        conn.execute(
            "INSERT OR IGNORE INTO shortcuts (profile_id, center_id, offer, created_at) VALUES (?, ?, ?, ?)",
            (profile_id, center_id, offer.key, datetime.now(UTC).isoformat()),
        )
    else:
        conn.execute(
            "DELETE FROM shortcuts WHERE profile_id = ? AND center_id = ? AND offer = ?",
            (profile_id, center_id, offer.key),
        )
