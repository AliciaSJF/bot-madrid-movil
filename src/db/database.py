"""Conexión a SQLite y esquema. Los instantes se guardan en UTC (ISO 8601)."""

import sqlite3
from pathlib import Path

from src.offers import LEGACY_SERVICES

# offer = "sección|categoría|tarjeta" (src/offers.py). Hasta la versión 1 era service ('multitrabajo' | 'piscina').
JOBS_TABLE = """
CREATE TABLE IF NOT EXISTS {name} (
    id          INTEGER PRIMARY KEY,
    profile_id  INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    center      TEXT NOT NULL,
    center_id   INTEGER REFERENCES centers(portal_id),
    activity    TEXT NOT NULL DEFAULT '',
    offer       TEXT NOT NULL,
    slot_at     TEXT NOT NULL,
    mode        TEXT NOT NULL CHECK (mode IN ('reservar', 'observar')),
    on_free     TEXT CHECK (on_free IN ('reservar', 'avisar')),
    dry_run     INTEGER NOT NULL DEFAULT 1,
    status      TEXT NOT NULL,
    result_message TEXT,
    source_job_id INTEGER REFERENCES jobs(id),
    fallback_watch INTEGER NOT NULL DEFAULT 0,
    recurrence_id INTEGER REFERENCES recurrences(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT
);
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS profiles (
    id                  INTEGER PRIMARY KEY,
    display_name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color               TEXT NOT NULL,
    portal_username     TEXT NOT NULL,
    portal_password_enc TEXT NOT NULL,
    telegram_chat_id    TEXT,
    telegram_link_code  TEXT,
    telegram_link_expires TEXT,
    portal_status       TEXT NOT NULL DEFAULT 'sin_probar',
    portal_checked_at   TEXT,
    portal_message      TEXT,
    pay_with_wallet     INTEGER NOT NULL DEFAULT 1,
    created_at          TEXT NOT NULL
);

-- Centros deportivos municipales tal como los lista el portal; portal_id es su facility_code
-- (la dirección solo la tienen los que se trajeron de la lista antigua por servicio)
CREATE TABLE IF NOT EXISTS centers (
    portal_id   INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    address     TEXT NOT NULL DEFAULT '',
    updated_at  TEXT NOT NULL
);

-- Qué se puede reservar en cada centro (src/offers.py): offer = "sección|categoría|tarjeta"
CREATE TABLE IF NOT EXISTS catalog (
    center_id   INTEGER NOT NULL REFERENCES centers(portal_id) ON DELETE CASCADE,
    offer       TEXT NOT NULL,
    position    INTEGER NOT NULL,
    PRIMARY KEY (center_id, offer)
);

-- Cuándo se leyó el catálogo de cada centro (también si salió vacío)
CREATE TABLE IF NOT EXISTS catalog_fetches (
    center_id   INTEGER PRIMARY KEY REFERENCES centers(portal_id) ON DELETE CASCADE,
    fetched_at  TEXT NOT NULL
);

-- Atajos de cada perfil: las ofertas que reserva a menudo (salen arriba en «Reservar»)
CREATE TABLE IF NOT EXISTS shortcuts (
    profile_id  INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    center_id   INTEGER NOT NULL REFERENCES centers(portal_id) ON DELETE CASCADE,
    offer       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (profile_id, center_id, offer)
);

-- Favoritos de cada perfil (por centro, valen para todos los servicios)
CREATE TABLE IF NOT EXISTS favorites (
    profile_id  INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    portal_id   INTEGER NOT NULL REFERENCES centers(portal_id) ON DELETE CASCADE,
    PRIMARY KEY (profile_id, portal_id)
);

-- Reservas que se repiten cada semana: mismo turno (día de la semana + hora, en Madrid).
-- El programador crea con antelación un job normal por cada semana (jobs.recurrence_id).
CREATE TABLE IF NOT EXISTS recurrences (
    id          INTEGER PRIMARY KEY,
    profile_id  INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    center_id   INTEGER NOT NULL REFERENCES centers(portal_id),
    center      TEXT NOT NULL,
    activity    TEXT NOT NULL DEFAULT '',
    offer       TEXT NOT NULL,
    weekday     INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
    time        TEXT NOT NULL,
    fallback_watch INTEGER NOT NULL DEFAULT 1,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

{jobs}

CREATE INDEX IF NOT EXISTS idx_jobs_profile ON jobs(profile_id, slot_at);

-- Historial de cada programación: qué hizo el bot y qué pasó (sin datos sensibles)
CREATE TABLE IF NOT EXISTS attempts (
    id          INTEGER PRIMARY KEY,
    job_id      INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    at          TEXT NOT NULL,
    action      TEXT NOT NULL,
    result      TEXT NOT NULL,
    message     TEXT NOT NULL DEFAULT ''
);

-- Última foto de los turnos de una oferta de un centro y un día (sirve a todos los perfiles).
-- day y time en hora de Madrid, tal como los muestra el portal.
CREATE TABLE IF NOT EXISTS slots (
    offer       TEXT NOT NULL,
    center_id   INTEGER NOT NULL,
    day         TEXT NOT NULL,
    time        TEXT NOT NULL,
    activity    TEXT NOT NULL DEFAULT '',
    free        INTEGER NOT NULL,
    total       INTEGER NOT NULL,
    selectable  INTEGER NOT NULL,
    PRIMARY KEY (offer, center_id, day, activity, time)
);

-- Cuándo se consultó cada día (también los días sin turnos)
CREATE TABLE IF NOT EXISTS slot_fetches (
    offer       TEXT NOT NULL,
    center_id   INTEGER NOT NULL,
    day         TEXT NOT NULL,
    fetched_at  TEXT NOT NULL,
    PRIMARY KEY (offer, center_id, day)
);
""".replace("{jobs}", JOBS_TABLE.format(name="jobs").strip())


# Columnas añadidas después de crear la tabla: (tabla, columna, definición).
# CREATE TABLE IF NOT EXISTS no las añade en una BD que ya existía.
MIGRATIONS = [
    ("profiles", "portal_status", "TEXT NOT NULL DEFAULT 'sin_probar'"),
    ("profiles", "portal_checked_at", "TEXT"),
    ("profiles", "portal_message", "TEXT"),
    ("jobs", "center_id", "INTEGER REFERENCES centers(portal_id)"),
    ("jobs", "activity", "TEXT NOT NULL DEFAULT ''"),
    ("profiles", "telegram_link_code", "TEXT"),
    ("profiles", "telegram_link_expires", "TEXT"),
    ("jobs", "result_message", "TEXT"),
    ("jobs", "source_job_id", "INTEGER REFERENCES jobs(id)"),
    ("jobs", "updated_at", "TEXT"),
    ("profiles", "home_center_id", "INTEGER REFERENCES centers(portal_id) ON DELETE SET NULL"),
    ("jobs", "fallback_watch", "INTEGER NOT NULL DEFAULT 0"),
    ("profiles", "pay_with_wallet", "INTEGER NOT NULL DEFAULT 1"),
    ("jobs", "recurrence_id", "INTEGER REFERENCES recurrences(id) ON DELETE SET NULL"),
]

# Versión del esquema (PRAGMA user_version) tras los cambios que no son solo añadir columnas
SCHEMA_VERSION = 1


def db_path(data_dir: Path) -> Path:
    return data_dir / "bot.db"


def connect(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    # FastAPI puede abrir la conexión (dependencia) en un hilo del pool y usarla en otro.
    # Cada petición tiene su propia conexión y la usa de forma secuencial, así que no hay acceso concurrente.
    conn = sqlite3.connect(db_path(data_dir), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(data_dir: Path) -> None:
    conn = connect(data_dir)
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, definition in MIGRATIONS:
        if column not in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < 1:
        _to_offers(conn)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _to_offers(conn: sqlite3.Connection) -> None:
    """Versión 1 (14/12): el servicio fijo de la Home pasa a ser una oferta del centro.

    jobs se reconstruye (SQLite no quita un CHECK de otra forma) conservando ids e historial; la
    foto de turnos es una caché y se borra; center_services lo sustituye catalog.
    """
    if "service" in _columns(conn, "jobs"):
        cases = " ".join(f"WHEN '{old}' THEN '{new}'" for old, new in LEGACY_SERVICES.items())
        columns = ("id, profile_id, center, center_id, activity, {offer}, slot_at, mode, on_free, dry_run, "
                   "status, result_message, source_job_id, created_at, updated_at")
        conn.commit()
        # Con las claves ajenas activas, borrar la tabla vieja borraría en cascada el historial (attempts)
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.executescript(
                "BEGIN;"
                + JOBS_TABLE.format(name="jobs_v1")
                + f"INSERT INTO jobs_v1 ({columns.format(offer='offer')}) "
                f"SELECT {columns.format(offer=f'CASE service {cases} ELSE service END')} FROM jobs;"
                "DROP TABLE jobs;"
                "ALTER TABLE jobs_v1 RENAME TO jobs;"
                "CREATE INDEX IF NOT EXISTS idx_jobs_profile ON jobs(profile_id, slot_at);"
                "COMMIT;"
            )
            problems = conn.execute("PRAGMA foreign_key_check").fetchall()
            if problems:
                raise sqlite3.IntegrityError(f"Claves ajenas rotas tras migrar jobs: {len(problems)}")
        finally:
            conn.execute("PRAGMA foreign_keys = ON")
    for table in ("slots", "slot_fetches"):
        if "service" in _columns(conn, table):
            conn.execute(f"DROP TABLE {table}")
    conn.execute("DROP TABLE IF EXISTS center_services")
    conn.executescript(SCHEMA)  # vuelve a crear lo borrado con la forma nueva


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
