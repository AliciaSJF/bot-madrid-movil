"""Centros guardados localmente, favoritos y centro principal de cada perfil.

La lista se copia del portal (Home → «Centros deportivos municipales») para no consultarlo cada vez.
"""

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(frozen=True)
class Center:
    portal_id: int
    name: str
    address: str = ""
    is_favorite: bool = False


def upsert_centers(conn: sqlite3.Connection, centers: Iterable[tuple[int, str]]) -> int:
    """Guarda (portal_id, nombre). No borra los que falten: los usan jobs y favoritos antiguos."""
    now = datetime.now(UTC).isoformat()
    rows = list(centers)
    conn.executemany(
        "INSERT INTO centers (portal_id, name, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(portal_id) DO UPDATE SET name = excluded.name, updated_at = excluded.updated_at",
        [(pid, name, now) for pid, name in rows],
    )
    return len(rows)


def list_centers(conn: sqlite3.Connection, profile_id: int) -> list[Center]:
    """Todos los centros: favoritos del perfil primero y después por nombre."""
    rows = conn.execute(
        "SELECT c.portal_id, c.name, c.address, f.portal_id IS NOT NULL AS is_favorite "
        "FROM centers c "
        "LEFT JOIN favorites f ON f.portal_id = c.portal_id AND f.profile_id = ? "
        "ORDER BY is_favorite DESC, c.name COLLATE NOCASE",
        (profile_id,),
    ).fetchall()
    return [Center(r["portal_id"], r["name"], r["address"], bool(r["is_favorite"])) for r in rows]


def get_center(conn: sqlite3.Connection, portal_id: int) -> Center | None:
    row = conn.execute("SELECT portal_id, name, address FROM centers WHERE portal_id = ?", (portal_id,)).fetchone()
    return Center(row["portal_id"], row["name"], row["address"]) if row else None


def last_updated(conn: sqlite3.Connection) -> datetime | None:
    row = conn.execute("SELECT MAX(updated_at) AS t FROM centers").fetchone()
    return datetime.fromisoformat(row["t"]) if row and row["t"] else None


def add_favorites(conn: sqlite3.Connection, profile_id: int, portal_ids: Iterable[int]) -> None:
    conn.executemany(
        "INSERT OR IGNORE INTO favorites (profile_id, portal_id) VALUES (?, ?)",
        [(profile_id, pid) for pid in portal_ids],
    )


def set_favorite(conn: sqlite3.Connection, profile_id: int, portal_id: int, favorite: bool) -> None:
    if favorite:
        add_favorites(conn, profile_id, [portal_id])
    else:
        conn.execute("DELETE FROM favorites WHERE profile_id = ? AND portal_id = ?", (profile_id, portal_id))


def home_center(conn: sqlite3.Connection, profile_id: int) -> Center | None:
    """Centro principal del perfil: el elegido, o si no, su primer favorito por nombre."""
    row = conn.execute(
        "SELECT c.portal_id, c.name, c.address FROM profiles p JOIN centers c ON c.portal_id = p.home_center_id "
        "WHERE p.id = ?",
        (profile_id,),
    ).fetchone()
    if row:
        return Center(row["portal_id"], row["name"], row["address"], False)
    favorites = [c for c in list_centers(conn, profile_id) if c.is_favorite]
    return favorites[0] if favorites else None


def set_home_center(conn: sqlite3.Connection, profile_id: int, portal_id: int) -> None:
    conn.execute("UPDATE profiles SET home_center_id = ? WHERE id = ?", (portal_id, profile_id))
