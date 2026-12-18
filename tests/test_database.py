"""Migraciones de la BD: una instalación antigua (servicio fijo) pasa a ofertas sin perder historial."""

import sqlite3

from src.db import jobs as jobs_repo
from src.db.database import SCHEMA_VERSION, connect, db_path, init_db
from src.offers import Offer

# Esquema de antes del 14/12 (solo lo que importa para migrar)
OLD_SCHEMA = """
CREATE TABLE profiles (
    id INTEGER PRIMARY KEY, display_name TEXT NOT NULL UNIQUE COLLATE NOCASE, color TEXT NOT NULL,
    portal_username TEXT NOT NULL, portal_password_enc TEXT NOT NULL, telegram_chat_id TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE centers (portal_id INTEGER PRIMARY KEY, name TEXT NOT NULL, address TEXT NOT NULL DEFAULT '',
                      updated_at TEXT NOT NULL);
CREATE TABLE center_services (
    portal_id INTEGER NOT NULL REFERENCES centers(portal_id) ON DELETE CASCADE,
    service TEXT NOT NULL CHECK (service IN ('multitrabajo', 'piscina')),
    PRIMARY KEY (portal_id, service)
);
CREATE TABLE favorites (profile_id INTEGER NOT NULL, portal_id INTEGER NOT NULL, PRIMARY KEY (profile_id, portal_id));
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    center TEXT NOT NULL,
    center_id INTEGER REFERENCES centers(portal_id),
    activity TEXT NOT NULL DEFAULT '',
    service TEXT NOT NULL CHECK (service IN ('multitrabajo', 'piscina')),
    slot_at TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('reservar', 'observar')),
    on_free TEXT CHECK (on_free IN ('reservar', 'avisar')),
    dry_run INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    result_message TEXT,
    source_job_id INTEGER REFERENCES jobs(id),
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE TABLE attempts (
    id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    at TEXT NOT NULL, action TEXT NOT NULL, result TEXT NOT NULL, message TEXT NOT NULL DEFAULT ''
);
CREATE TABLE slots (service TEXT NOT NULL, center_id INTEGER NOT NULL, day TEXT NOT NULL, time TEXT NOT NULL,
    activity TEXT NOT NULL DEFAULT '', free INTEGER NOT NULL, total INTEGER NOT NULL, selectable INTEGER NOT NULL,
    PRIMARY KEY (service, center_id, day, activity, time));
CREATE TABLE slot_fetches (service TEXT NOT NULL, center_id INTEGER NOT NULL, day TEXT NOT NULL,
    fetched_at TEXT NOT NULL, PRIMARY KEY (service, center_id, day));

INSERT INTO profiles VALUES (1, 'Alicia', '#0f766e', 'a@example.com', 'x', NULL, '2026-09-30T00:00:00+00:00');
INSERT INTO centers VALUES (58, 'Daoíz y Velarde', 'Plaza', '2026-09-30T00:00:00+00:00');
INSERT INTO center_services VALUES (58, 'multitrabajo'), (58, 'piscina');
INSERT INTO jobs VALUES
    (1, 1, 'Daoíz y Velarde', 58, 'SALA', 'multitrabajo', '2026-10-01T17:00:00+00:00', 'reservar', NULL, 0,
     'reservado', 'Pagada', NULL, '2026-09-29T00:00:00+00:00', NULL),
    (2, 1, 'Daoíz y Velarde', 58, 'Nado libre · Calle central', 'piscina', '2026-10-02T17:00:00+00:00',
     'observar', 'avisar', 0, 'expirado', NULL, 1, '2026-09-29T00:00:00+00:00', NULL);
INSERT INTO attempts VALUES (1, 1, '2026-09-29T17:00:00+00:00', 'confirmar', 'reservado', 'operación 1');
INSERT INTO slots VALUES ('multitrabajo', 58, '2026-10-01', '19:00', 'SALA', 3, 10, 1);
INSERT INTO slot_fetches VALUES ('multitrabajo', 58, '2026-10-01', '2026-09-30T10:00:00+00:00');
"""


def test_old_install_is_migrated_keeping_jobs_and_history(tmp_path):
    raw = sqlite3.connect(db_path(tmp_path))
    raw.executescript(OLD_SCHEMA)
    raw.close()

    init_db(tmp_path)
    conn = connect(tmp_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION

    sala = jobs_repo.get_job(conn, 1)
    pool = jobs_repo.get_job(conn, 2)
    assert sala.offer == Offer("uso_libre", "", "Sala multitrabajo")
    assert pool.offer == Offer("uso_libre", "", "Nado libre en piscina cubierta")
    assert (sala.status, sala.result_message, pool.on_free) == ("reservado", "Pagada", "avisar")
    assert conn.execute("SELECT source_job_id FROM jobs WHERE id = 2").fetchone()[0] == 1
    assert [a.message for a in jobs_repo.list_attempts(conn, 1)] == ["operación 1"]  # sin borrar en cascada
    # Columnas nuevas con el comportamiento de antes: sin vigilancia de respaldo y pagando con el monedero
    assert not sala.fallback_watch
    assert conn.execute("SELECT pay_with_wallet FROM profiles WHERE id = 1").fetchone()[0] == 1

    # La caché de turnos se rehace con la forma nueva; center_services desaparece
    assert "offer" in {r["name"] for r in conn.execute("PRAGMA table_info(slots)")}
    assert conn.execute("SELECT COUNT(*) FROM slots").fetchone()[0] == 0
    assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'center_services'").fetchone() is None
    # Las claves ajenas siguen activas y apuntan a la tabla nueva
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.execute("UPDATE jobs SET source_job_id = NULL")
    conn.execute("DELETE FROM jobs WHERE id = 1")
    assert conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
    # Ya no hay CHECK de servicio: se guarda cualquier oferta
    jobs_repo.create_job(conn, 1, 58, "Daoíz y Velarde", "Pilates", Offer("clases", "Actividades en sala", "Pilates"),
                         sala.slot_at, "reservar", None)
    conn.close()

    init_db(tmp_path)  # una segunda vez no cambia nada
    conn = connect(tmp_path)
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 2
    conn.close()


def test_new_install_starts_at_the_current_version(tmp_path):
    init_db(tmp_path)
    init_db(tmp_path)
    conn = connect(tmp_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
    assert "offer" in columns and "service" not in columns
    assert "home_center_id" in {r["name"] for r in conn.execute("PRAGMA table_info(profiles)")}
    conn.close()
