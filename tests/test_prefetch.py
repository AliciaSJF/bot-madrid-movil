from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from cryptography.fernet import Fernet

from src import portal
from src.config import Settings
from src.core import prefetch
from src.db import catalog as catalog_repo
from src.db import centers as centers_repo
from src.db import crypto
from src.db import profiles as profiles_repo
from src.db import slots as slots_repo
from src.db.database import connect, init_db
from src.offers import Offer, Target
from src.portal.catalog import PortalCenter
from src.portal.slots import PortalSlot

MADRID = ZoneInfo("Europe/Madrid")
NOW = datetime(2026, 9, 30, 12, 0, tzinfo=MADRID)
PILATES = Offer("clases", "Actividades en sala", "Pilates")
SALA = Offer("uso_libre", "", "Sala multitrabajo")


@pytest.fixture
def settings(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path, fernet_key=Fernet.generate_key().decode())
    init_db(s.data_dir)
    conn = connect(s.data_dir)
    profiles_repo.create_profile(conn, "Alicia", "#0f766e", "a@example.com", crypto.encrypt(s, "x"))
    conn.commit()
    conn.close()
    return s


@pytest.fixture
def fake_portal(monkeypatch):
    calls = {"centers": 0, "catalog": [], "slots": []}

    def fetch_centers(_settings, _pid):
        calls["centers"] += 1
        return [PortalCenter(2, "La Fundi"), PortalCenter(1, "Aluche")]

    def fetch_catalog(_settings, _pid, name):
        calls["catalog"].append(name)
        return [PILATES, SALA]

    def fetch_slots_many(_settings, _pid, targets, days):
        calls["slots"].append(list(targets))
        return {t: [PortalSlot(days[0], time(19), "Pilates", 3, 20, True)] for t in targets}

    monkeypatch.setattr(portal, "fetch_centers", fetch_centers)
    monkeypatch.setattr(portal, "fetch_catalog", fetch_catalog)
    monkeypatch.setattr(portal, "fetch_slots_many", fetch_slots_many)
    return calls


def _db(settings, action):
    conn = connect(settings.data_dir)
    try:
        result = action(conn)
        conn.commit()
        return result
    finally:
        conn.close()


def test_first_prefetch_without_home_center_only_loads_centers(settings, fake_portal):
    prefetch.prefetch(settings, 1, NOW)
    assert fake_portal == {"centers": 1, "catalog": [], "slots": []}


def test_prefetch_loads_home_catalog_and_shortcut_slots_in_one_visit(settings, fake_portal):
    prefetch.prefetch(settings, 1, NOW)
    _db(settings, lambda c: centers_repo.set_favorite(c, 1, 2, True))  # el primer favorito es el principal
    prefetch.prefetch(settings, 1, NOW)
    assert fake_portal["catalog"] == ["La Fundi"]
    assert fake_portal["slots"] == []  # sin atajos todavía

    def add_shortcuts(conn):
        catalog_repo.set_shortcut(conn, 1, 2, PILATES, True)
        catalog_repo.set_shortcut(conn, 1, 2, SALA, True)

    _db(settings, add_shortcuts)
    prefetch.prefetch(settings, 1, NOW)
    assert fake_portal["slots"] == [[Target(2, "La Fundi", PILATES), Target(2, "La Fundi", SALA)]]
    assert len(_db(settings, lambda c: slots_repo.list_slots(c, PILATES.key, 2, [NOW.date()]))) == 1
    assert fake_portal["centers"] == 1 and len(fake_portal["catalog"]) == 1  # no se repiten en el mismo día


def test_second_prefetch_soon_after_does_not_touch_portal(settings, fake_portal):
    prefetch.prefetch(settings, 1, NOW)
    _db(settings, lambda c: (centers_repo.set_favorite(c, 1, 2, True), catalog_repo.set_shortcut(c, 1, 2, SALA, True)))
    prefetch.prefetch(settings, 1, NOW)
    prefetch.prefetch(settings, 1, NOW + timedelta(minutes=2))
    assert len(fake_portal["slots"]) == 1


def test_schedule_is_off_in_tests(settings):
    assert prefetch.schedule_prefetch(settings, 1) is False
