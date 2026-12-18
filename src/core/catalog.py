"""Traer del portal la lista de centros y lo que ofrece cada uno, y guardarlo."""

import sqlite3
from datetime import UTC, datetime, timedelta

from src import portal
from src.config import Settings
from src.core.connection import with_session
from src.db import catalog as catalog_repo
from src.db import centers as centers_repo
from src.offers import Offer, Target

# La lista de centros y lo que ofrece cada uno cambian poco: se renuevan solos pasado este tiempo
MAX_AGE = timedelta(days=1)


def refresh_centers(conn: sqlite3.Connection, settings: Settings, profile_id: int) -> int:
    """Actualiza la lista de centros desde la Home del portal. Devuelve cuántos hay."""
    found = with_session(conn, settings, profile_id, lambda: portal.fetch_centers(settings, profile_id))
    count = centers_repo.upsert_centers(conn, ((c.portal_id, c.name) for c in found))
    conn.commit()
    return count


def refresh_catalog(conn: sqlite3.Connection, settings: Settings, profile_id: int, center_id: int) -> int:
    """Lee en el portal lo que se puede reservar en el centro. Devuelve cuántas ofertas hay."""
    center = centers_repo.get_center(conn, center_id)
    if center is None:
        raise portal.PortalError("Ese centro no está en la lista: actualízala primero.")
    offers = with_session(conn, settings, profile_id, lambda: portal.fetch_catalog(settings, profile_id, center.name))
    count = catalog_repo.replace_catalog(conn, center_id, offers, datetime.now(UTC))
    conn.commit()
    return count


def centers_stale(conn: sqlite3.Connection) -> bool:
    updated = centers_repo.last_updated(conn)
    return updated is None or datetime.now(UTC) - updated > MAX_AGE


def catalog_stale(conn: sqlite3.Connection, center_id: int) -> bool:
    fetched = catalog_repo.fetched_at(conn, center_id)
    return fetched is None or datetime.now(UTC) - fetched > MAX_AGE


def target(conn: sqlite3.Connection, center_id: int, offer: Offer, center_name: str = "") -> Target:
    """Lo que hay que abrir en el portal. El nombre del centro sale de la lista guardada (se pulsa por
    nombre); center_name solo se usa si el centro ya no está en ella."""
    center = centers_repo.get_center(conn, center_id)
    return Target(center_id, center.name if center else center_name, offer)
