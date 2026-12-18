"""Centros, catálogo de cada centro y navegación por centro (portal simulado con fixtures)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import pytest
from cryptography.fernet import Fernet
from playwright.sync_api import sync_playwright

from src import portal
from src.config import Settings
from src.core import catalog as core_catalog
from src.core import connection as core_connection
from src.core.connection import ConnectionCheck
from src.db import catalog as catalog_repo
from src.db import centers as centers_repo
from src.db import crypto
from src.db import profiles as profiles_repo
from src.db.database import connect, init_db
from src.offers import Offer, Target
from src.portal import selectors as sel
from src.portal.catalog import (
    MenuEntry,
    PortalCenter,
    menu_entries,
    open_target,
    parse_home_centers,
    parse_menu_kinds,
    read_center_offers,
)
from src.portal.errors import PortalError
from src.portal.slots import read_slots

FIXTURES = Path(__file__).parent / "fixtures"
PILATES = Offer("clases", "Actividades en sala", "Pilates")
SALA = Offer("uso_libre", "", "Sala multitrabajo")
BALONCESTO = Offer("clases", "Otras actividades", "Baloncesto acondicionamiento")


# --- ofertas -------------------------------------------------------------------------

def test_offer_key_round_trip():
    assert Offer.parse(PILATES.key) == PILATES
    assert PILATES.key == "clases|Actividades en sala|Pilates"
    assert PILATES.path == ("Actividades en sala", "Pilates")
    assert SALA.path == ("Sala multitrabajo",)


@pytest.mark.parametrize("key", ["", "multitrabajo", "otra|x|Pilates", "clases|x|", "a|b|c|d"])
def test_offer_rejects_bad_keys(key):
    with pytest.raises(ValueError):
        Offer.parse(key)


# --- lectura del HTML ------------------------------------------------------------------

def test_home_centers_come_from_the_page_script():
    html = (FIXTURES / "home_page.html").read_text(encoding="utf-8")
    assert parse_home_centers(html) == [
        PortalCenter(2, "La Fundi"), PortalCenter(75, "Adelfas"), PortalCenter(35, "Ángel Nieto"),
    ]


def test_menu_entries_keep_only_bookable_sections_in_order():
    html = (FIXTURES / "center_page.html").read_text(encoding="utf-8")
    kinds = parse_menu_kinds(html)
    assert kinds["Actividades en sala"] == "submenu" and kinds["Sala multitrabajo"] == "menu"
    sections = [
        {"title": "Reserva de clases abiertas",
         "cards": ["Oferta de actividades por día y centro", "Actividades en sala", "Cubo Gym Cross training / Funcional"]},
        {"title": "Alquiler de unidades deportivas", "cards": ["Deportes de pelota"]},
        {"title": "Entradas de uso libre", "cards": ["Oferta de entradas por uso y centro", "Sala multitrabajo"]},
    ]
    assert menu_entries(sections, kinds) == [
        MenuEntry("clases", "Actividades en sala", True),
        MenuEntry("clases", "Cubo Gym Cross training / Funcional", False),
        MenuEntry("uso_libre", "Sala multitrabajo", False),
    ]


def test_unknown_menu_script_is_an_error():
    with pytest.raises(PortalError, match="menú del centro"):
        menu_entries([{"title": "Entradas de uso libre", "cards": ["Sala multitrabajo"]}], {})


# --- navegación (portal simulado: cada ruta sirve una fixture) -------------------------------

@pytest.fixture
def page():
    pages = {
        "/DeportesWeb/Home": "home_page.html",
        sel.CENTER_PAGE_PATH: "center_page.html",
        "/DeportesWeb/Modulos/VentaServicios/Eventos/AltaEventos": "slots_page.html",
    }

    def serve(route):
        name = pages.get(urlparse(route.request.url).path)
        if name is None:
            return route.abort()
        route.fulfill(body=(FIXTURES / name).read_text(encoding="utf-8"), content_type="text/html; charset=utf-8")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        p = browser.new_page()
        p.set_default_timeout(5_000)
        p.route(f"{sel.BASE_URL}/**", serve)
        p.goto(sel.HOME_URL)
        yield p
        browser.close()


def test_read_center_offers_opens_each_category(page):
    from src.portal.catalog import open_center_page

    open_center_page(page, "La Fundi")
    assert read_center_offers(page, "La Fundi") == [
        Offer("clases", "Actividades en sala", "Fitness"),
        PILATES,
        Offer("clases", "", "Cubo Gym Cross training / Funcional"),
        BALONCESTO,
        SALA,
    ]


@pytest.mark.parametrize("offer", [PILATES, SALA, BALONCESTO])
def test_open_target_reaches_the_slots(page, offer):
    open_target(page, Target(2, "La Fundi", offer))
    assert "AltaEventos" in page.url
    assert read_slots(page, datetime(2026, 12, 16).date())


def test_open_target_fails_clearly_if_the_offer_is_gone(page):
    with pytest.raises(PortalError, match="ya no ofrece «Yoga»"):
        open_target(page, Target(2, "La Fundi", Offer("clases", "Actividades en sala", "Yoga")))


def test_open_target_fails_clearly_if_the_center_is_gone(page):
    with pytest.raises(PortalError, match="«Cerrado» ya no aparece"):
        open_target(page, Target(99, "Cerrado", SALA))


# --- BD y refresco ---------------------------------------------------------------------

@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path, fernet_key=Fernet.generate_key().decode())


@pytest.fixture
def conn(settings):
    init_db(settings.data_dir)
    c = connect(settings.data_dir)
    yield c
    c.close()


@pytest.fixture
def profile_id(conn, settings):
    pid = profiles_repo.create_profile(conn, "Alicia", "#0f766e", "a@example.com", crypto.encrypt(settings, "x"))
    conn.commit()
    return pid


def test_refresh_centers_keeps_addresses_and_does_not_delete(monkeypatch, conn, settings, profile_id):
    conn.execute("INSERT INTO centers (portal_id, name, address, updated_at) VALUES (58, 'Daoíz', 'Plaza', 'x')")
    monkeypatch.setattr(portal, "fetch_centers", lambda *_: [PortalCenter(2, "La Fundi"), PortalCenter(58, "Daoíz y Velarde")])

    assert core_catalog.refresh_centers(conn, settings, profile_id) == 2
    centers = {c.portal_id: c for c in centers_repo.list_centers(conn, profile_id)}
    assert centers[58] == centers_repo.Center(58, "Daoíz y Velarde", "Plaza")
    assert centers[2].name == "La Fundi"
    assert not core_catalog.centers_stale(conn)


def test_refresh_catalog_replaces_the_center_offers(monkeypatch, conn, settings, profile_id):
    centers_repo.upsert_centers(conn, [(2, "La Fundi")])
    calls = []

    def fetch(_settings, _pid, name):
        calls.append(name)
        return [PILATES, SALA] if len(calls) == 1 else [SALA]

    monkeypatch.setattr(portal, "fetch_catalog", fetch)
    assert core_catalog.refresh_catalog(conn, settings, profile_id, 2) == 2
    assert catalog_repo.list_catalog(conn, 2) == [PILATES, SALA]
    assert core_catalog.refresh_catalog(conn, settings, profile_id, 2) == 1
    assert catalog_repo.list_catalog(conn, 2) == [SALA]
    assert calls == ["La Fundi", "La Fundi"]  # se pulsa por nombre
    assert not core_catalog.catalog_stale(conn, 2)
    assert core_catalog.catalog_stale(conn, 75)


def test_catalog_is_stale_after_a_day(conn):
    centers_repo.upsert_centers(conn, [(2, "La Fundi")])
    catalog_repo.replace_catalog(conn, 2, [SALA], datetime.now(UTC) - timedelta(days=2))
    assert core_catalog.catalog_stale(conn, 2)


def test_refresh_logs_in_again_once_if_session_expired(monkeypatch, conn, settings, profile_id):
    calls = {"fetch": 0, "login": 0}

    def fetch(*_args):
        calls["fetch"] += 1
        if calls["fetch"] == 1:
            raise portal.SessionExpired("caducada")
        return [PortalCenter(2, "La Fundi")]

    def login(*_args):
        calls["login"] += 1
        return ConnectionCheck("ok", "Sesión iniciada correctamente.")

    monkeypatch.setattr(portal, "fetch_centers", fetch)
    monkeypatch.setattr(core_connection, "check_connection", login)

    assert core_catalog.refresh_centers(conn, settings, profile_id) == 1
    assert calls == {"fetch": 2, "login": 1}


def test_refresh_stops_if_login_fails(monkeypatch, conn, settings, profile_id):
    def fetch(*_args):
        raise portal.SessionExpired("caducada")

    monkeypatch.setattr(portal, "fetch_centers", fetch)
    monkeypatch.setattr(core_connection, "check_connection", lambda *_: ConnectionCheck("rechazado", "Contraseña mal"))

    with pytest.raises(portal.PortalError, match="Contraseña mal"):
        core_catalog.refresh_centers(conn, settings, profile_id)


def test_favorites_home_center_and_shortcuts_are_per_profile(conn, settings, profile_id):
    other = profiles_repo.create_profile(conn, "Pareja", "#1d4ed8", "b@example.com", crypto.encrypt(settings, "y"))
    centers_repo.upsert_centers(conn, [(1, "Aluche"), (2, "La Fundi")])
    assert centers_repo.home_center(conn, profile_id) is None

    centers_repo.set_favorite(conn, profile_id, 2, True)
    assert [c.name for c in centers_repo.list_centers(conn, profile_id)] == ["La Fundi", "Aluche"]
    assert [c.name for c in centers_repo.list_centers(conn, other)] == ["Aluche", "La Fundi"]
    assert centers_repo.home_center(conn, profile_id).portal_id == 2  # sin elegir: el primer favorito
    centers_repo.set_home_center(conn, profile_id, 1)
    assert centers_repo.home_center(conn, profile_id).portal_id == 1
    assert centers_repo.home_center(conn, other) is None

    catalog_repo.set_shortcut(conn, profile_id, 2, PILATES, True)
    catalog_repo.set_shortcut(conn, profile_id, 2, PILATES, True)  # sin duplicar
    catalog_repo.set_shortcut(conn, profile_id, 2, SALA, True)
    assert catalog_repo.list_shortcuts(conn, profile_id) == [(2, PILATES), (2, SALA)]
    assert catalog_repo.list_shortcuts(conn, other) == []
    catalog_repo.set_shortcut(conn, profile_id, 2, PILATES, False)
    assert catalog_repo.list_shortcuts(conn, profile_id, 2) == [(2, SALA)]


def test_target_uses_the_stored_center_name(conn):
    centers_repo.upsert_centers(conn, [(2, "La Fundi")])
    assert core_catalog.target(conn, 2, SALA, "Nombre viejo") == Target(2, "La Fundi", SALA)
    assert core_catalog.target(conn, 99, SALA, "Nombre viejo") == Target(99, "Nombre viejo", SALA)
