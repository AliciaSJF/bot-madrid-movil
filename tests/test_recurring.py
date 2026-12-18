"""Reservas semanales: qué jobs crea la serie y cuándo (sin portal)."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from cryptography.fernet import Fernet

from src.config import Settings
from src.core import recurring
from src.db import centers as centers_repo
from src.db import crypto
from src.db import jobs as jobs_repo
from src.db import profiles as profiles_repo
from src.db import recurrences as recurrences_repo
from src.db.database import connect, init_db
from src.offers import Offer

PILATES = Offer("clases", "Actividades en sala", "Pilates")
MADRID = ZoneInfo("Europe/Madrid")
# Martes 15/12/2037 a las 10:00; la serie es los jueves a las 19:00
NOW = datetime(2037, 12, 15, 10, 0, tzinfo=MADRID)
THURSDAY = 3


@pytest.fixture
def settings(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path, fernet_key=Fernet.generate_key().decode())
    init_db(s.data_dir)
    conn = connect(s.data_dir)
    profiles_repo.create_profile(conn, "Alicia", "#0f766e", "a@example.com", crypto.encrypt(s, "x"))
    centers_repo.upsert_centers(conn, [(2, "La Fundi")])
    conn.commit()
    conn.close()
    return s


@pytest.fixture
def conn(settings):
    c = connect(settings.data_dir)
    yield c
    c.close()


def add_rule(conn, weekday=THURSDAY, at=time(19, 0), fallback_watch=True):
    rule_id = recurrences_repo.create(conn, 1, 2, "La Fundi", "Pilates", PILATES, weekday, at, fallback_watch)
    conn.commit()
    return rule_id


def jobs(conn):
    return sorted(jobs_repo.list_jobs(conn, 1), key=lambda j: j.slot_at)


def test_occurrences_fall_on_the_weekday(settings, conn):
    rule = recurrences_repo.get(conn, add_rule(conn))
    found = recurring.occurrences(rule, date(2037, 12, 15), date(2037, 12, 31), settings)
    assert found == [datetime(2037, 12, d, 19, 0, tzinfo=MADRID) for d in (17, 24, 31)]
    assert rule.label == "cada jueves a las 19:00"


def test_creates_one_job_for_the_opening_and_is_idempotent(settings, conn):
    rule_id = add_rule(conn)
    created = recurring.materialize(conn, settings, NOW)
    assert len(created) == 1
    (job,) = jobs(conn)
    assert job.slot_at.astimezone(MADRID) == datetime(2037, 12, 17, 19, 0, tzinfo=MADRID)
    assert (job.mode, job.status, job.recurrence_id, job.fallback_watch) == ("reservar", "esperando_apertura", rule_id, True)
    assert job.activity == "Pilates" and job.offer == PILATES
    assert recurring.materialize(conn, settings, NOW) == []
    assert recurring.materialize(conn, settings, NOW + timedelta(hours=1)) == []


def test_next_week_is_created_when_it_enters_the_horizon(settings, conn):
    add_rule(conn)
    recurring.materialize(conn, settings, NOW)
    # El jueves 24 a las 19:00 entra en los 7 días el jueves 17 a las 19:00
    assert recurring.materialize(conn, settings, datetime(2037, 12, 17, 18, 59, tzinfo=MADRID)) == []
    assert len(recurring.materialize(conn, settings, datetime(2037, 12, 17, 19, 0, tzinfo=MADRID))) == 1
    assert [j.slot_at.astimezone(MADRID).day for j in jobs(conn)] == [17, 24]


def test_never_creates_a_job_for_a_slot_that_already_opened(settings, conn):
    # Jueves 17 a las 19:00 abre el martes 15 a las 18:00: un minuto antes de prepararse ya no se crea
    add_rule(conn)
    assert recurring.materialize(conn, settings, datetime(2037, 12, 15, 17, 59, tzinfo=MADRID)) == []
    assert jobs(conn) == []


def test_cancelled_week_is_not_created_again(settings, conn):
    add_rule(conn)
    (job_id,) = recurring.materialize(conn, settings, NOW)
    jobs_repo.cancel_job(conn, job_id, 1)
    conn.commit()
    assert recurring.materialize(conn, settings, NOW) == []


def test_slot_already_planned_by_hand_is_not_duplicated(settings, conn):
    slot = datetime(2037, 12, 17, 19, 0, tzinfo=MADRID)
    jobs_repo.create_job(conn, 1, 2, "La Fundi", "Pilates", PILATES, slot, "reservar", None)
    add_rule(conn)
    assert recurring.materialize(conn, settings, NOW) == []


def test_stopped_series_creates_nothing_more(settings, conn):
    rule_id = add_rule(conn)
    recurrences_repo.stop(conn, rule_id, 1)
    conn.commit()
    assert recurring.materialize(conn, settings, NOW) == []
    assert recurrences_repo.list_active(conn) == []


def test_projected_weeks_for_the_calendar(settings, conn):
    add_rule(conn)
    recurring.materialize(conn, settings, NOW)
    found = recurring.projected(conn, settings, 1, date(2037, 12, 1), date(2038, 1, 10), NOW)
    # El 17 ya tiene job; los siguientes jueves se verán como «se planificará»
    assert [p.slot_at.day for p in found] == [24, 31, 7]


def test_scheduler_materializes_once_a_minute(settings, monkeypatch):
    from src.worker import scheduler

    calls = []
    monkeypatch.setattr(scheduler.core_recurring, "materialize", lambda c, s, now: calls.append(now) or [])
    worker = scheduler.Worker(settings)
    worker.schedule_tick(NOW)
    worker.schedule_tick(NOW + timedelta(seconds=30))
    worker.schedule_tick(NOW + timedelta(seconds=61))
    assert calls == [NOW, NOW + timedelta(seconds=61)]
