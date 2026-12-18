import sqlite3
from datetime import datetime, timedelta
from urllib.parse import urlencode

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from src import portal
from src.api.app import create_app
from src.config import Settings
from src.db import catalog as catalog_repo
from src.db import centers as centers_repo
from src.db import crypto
from src.db import slots as slots_repo
from src.db.database import connect, db_path
from src.offers import Offer

HOUSE_PASSWORD = "casa-segura-123"
PORTAL_PASSWORD = "portal-secreto-456"


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path, fernet_key=Fernet.generate_key().decode())


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings), follow_redirects=False)


def setup_house(client):
    r = client.post("/configurar", data={"password": HOUSE_PASSWORD, "password2": HOUSE_PASSWORD})
    assert r.status_code == 303


def create_profile(client, name="Alicia"):
    r = client.post(
        "/perfiles/nuevo",
        data={
            "display_name": name,
            "color": "#0f766e",
            "portal_username": f"{name.lower()}@example.com",
            "portal_password": PORTAL_PASSWORD,
        },
    )
    assert r.status_code == 303, r.text
    return r


CHOPERA = 30
SALA = Offer("uso_libre", "", "Sala multitrabajo")
PILATES = Offer("clases", "Actividades en sala", "Pilates")


def seed_centers(settings):
    """Centros y lo que ofrece La Chopera, como si se hubieran traído del portal."""
    conn = connect(settings.data_dir)
    centers_repo.upsert_centers(conn, [(CHOPERA, "La Chopera"), (1, "Aluche")])
    catalog_repo.replace_catalog(conn, CHOPERA, [PILATES, SALA], datetime.now(settings.zone))
    conn.commit()
    conn.close()


def seed_slot(settings, day, at="19:00", free=3, total=10, offer=SALA, center_id=CHOPERA, activity="SALA"):
    """Turno guardado como si se hubiera consultado en el portal."""
    from datetime import time

    conn = connect(settings.data_dir)
    slots_repo.replace_days(
        conn, offer.key, center_id, [day],
        [slots_repo.StoredSlot(day, time.fromisoformat(at), activity, free, total, free > 0)],
        datetime.now(settings.zone),
    )
    conn.commit()
    conn.close()


def book(client, settings, days=2, center_id=CHOPERA, offer=SALA, free=3, at="19:00", **overrides):
    seed_centers(settings)
    day = (datetime.now(settings.zone) + timedelta(days=days)).date()
    seed_slot(settings, day, at=at, offer=offer, center_id=center_id, free=free)
    data = {
        "o": offer.key,
        "slot_date": day.isoformat(),
        "slot_time": at,
        "mode": "reservar",
        "on_free": "reservar",
        "activity": "SALA",
    } | overrides
    return client.post(f"/reservar/c/{center_id}/programar", data=data)


def slots_url(center_id, offer, day=None):
    return f"/reservar/c/{center_id}/turnos?" + urlencode({"o": offer.key} | ({"dia": day.isoformat()} if day else {}))


def test_first_visit_asks_to_create_house_password(client):
    r = client.get("/")
    assert r.headers["location"] == "/configurar"


def test_setup_rejects_mismatched_passwords(client):
    r = client.post("/configurar", data={"password": HOUSE_PASSWORD, "password2": "otra-cosa-123"})
    assert r.status_code == 400
    assert client.get("/").headers["location"] == "/configurar"


def test_setup_only_once(client):
    setup_house(client)
    r = client.post("/configurar", data={"password": "intruso-1234", "password2": "intruso-1234"})
    assert r.headers["location"] == "/entrar"


def test_login_with_house_password(client, settings):
    setup_house(client)
    other = TestClient(create_app(settings), follow_redirects=False)
    assert other.get("/perfiles").headers["location"] == "/entrar"
    assert other.post("/entrar", data={"password": "incorrecta"}).status_code == 401
    assert other.post("/entrar", data={"password": HOUSE_PASSWORD}).headers["location"] == "/perfiles"
    assert other.get("/perfiles").status_code == 200


def test_new_profile_stores_password_encrypted(client, settings):
    setup_house(client)
    r = create_profile(client)
    assert r.headers["location"] == "/perfil"

    raw = db_path(settings.data_dir).read_bytes()
    assert PORTAL_PASSWORD.encode() not in raw
    conn = sqlite3.connect(db_path(settings.data_dir))
    (enc,) = conn.execute("SELECT portal_password_enc FROM profiles").fetchone()
    conn.close()
    assert crypto.decrypt(settings, enc) == PORTAL_PASSWORD


def test_duplicate_profile_name_is_rejected(client):
    setup_house(client)
    create_profile(client, "Alicia")
    r = client.post(
        "/perfiles/nuevo",
        data={"display_name": "alicia", "color": "#0f766e", "portal_username": "x", "portal_password": "y"},
    )
    assert r.status_code == 400


def test_profile_picker_switches_profile(client):
    setup_house(client)
    create_profile(client, "Alicia")
    create_profile(client, "Pareja")
    page = client.get("/perfiles").text
    assert "Alicia" in page and "Pareja" in page
    assert client.post("/perfiles/1/elegir").headers["location"] == "/reservas"
    assert 'aria-label="Cambiar de perfil (Alicia)"' in client.get("/reservas").text


def test_booking_needs_a_profile(client):
    setup_house(client)
    assert client.get("/reservar").headers["location"] == "/perfiles"


def test_book_and_list_jobs(client, settings):
    setup_house(client)
    create_profile(client)
    r = book(client, settings, days=1, free=0, mode="observar", on_free="avisar")
    assert r.headers["location"] == "/reservas"
    page = client.get("/reservas").text
    assert "La Chopera" in page
    assert "observar plazas libres (solo avisarme)" in page
    assert "Prueba" not in page  # el modo prueba ya no existe


def test_booking_in_the_past_is_rejected(client, settings):
    setup_house(client)
    create_profile(client)
    r = book(client, settings, days=-1)
    assert r.status_code == 400
    assert "ya ha pasado" in r.text


def test_slot_is_stored_in_utc(client, settings):
    setup_house(client)
    create_profile(client)
    book(client, settings)
    conn = sqlite3.connect(db_path(settings.data_dir))
    (slot_at,) = conn.execute("SELECT slot_at FROM jobs").fetchone()
    conn.close()
    stored = datetime.fromisoformat(slot_at)
    assert stored.utcoffset() == timedelta(0)
    assert stored.astimezone(settings.zone).strftime("%H:%M") == "19:00"


def test_cancel_only_own_active_jobs(client, settings):
    setup_house(client)
    create_profile(client, "Alicia")
    book(client, settings)
    create_profile(client, "Pareja")  # queda elegido Pareja

    client.post("/reservas/1/cancelar")
    client.post("/perfiles/1/elegir")
    assert "Planificada" in client.get("/reservas").text

    client.post("/reservas/1/cancelar")
    assert "Cancelado" in client.get("/reservas").text


def test_all_screens_render(client, settings):
    setup_house(client)
    assert client.get("/perfiles/nuevo").status_code == 200
    create_profile(client)
    book(client, settings)
    day = (datetime.now(settings.zone) + timedelta(days=2)).date().isoformat()
    for url in (
        "/perfiles", "/perfil", "/perfiles/1/editar", "/reservar/centros", f"/reservar/c/{CHOPERA}", slots_url(CHOPERA, SALA),
        f"/reservar/c/{CHOPERA}/programar?o={SALA.key}&dia={day}&hora=19:00&actividad=SALA", "/reservas",
    ):
        assert client.get(url).status_code == 200, url


def test_account_page_and_connection_check(client, monkeypatch):
    from src.api.routers import account
    from src.core.connection import ConnectionCheck

    setup_house(client)
    create_profile(client)
    assert "Sin probar" in client.get("/perfil").text

    def fake_check(conn, _settings, profile_id):
        from src.db import profiles as profiles_repo

        profiles_repo.set_portal_status(conn, profile_id, "ok", "Sesión iniciada correctamente.")
        conn.commit()
        return ConnectionCheck("ok", "Sesión iniciada correctamente.")

    monkeypatch.setattr(account, "check_connection", fake_check)
    assert client.post("/perfil/probar").headers["location"] == "/perfil"
    page = client.get("/perfil").text
    assert "Conectada" in page and "Conexión correcta" in page


def test_reservar_opens_the_home_center_or_the_list(client, settings):
    setup_house(client)
    create_profile(client)
    assert client.get("/reservar").headers["location"] == "/reservar/centros"
    seed_centers(settings)
    client.post(f"/favoritos/{CHOPERA}", data={"favorite": "true"})
    assert client.get("/reservar").headers["location"] == f"/reservar/c/{CHOPERA}"  # el primer favorito
    client.post("/reservar/c/1/principal")
    assert client.get("/reservar").headers["location"] == "/reservar/c/1"
    assert "Tu centro principal" in client.get("/reservar/centros").text


def test_center_list_has_favorites_first(client, settings):
    setup_house(client)
    create_profile(client)
    seed_centers(settings)

    page = client.get("/reservar/centros").text
    assert page.index("Aluche") < page.index("La Chopera")  # por nombre
    r = client.post(f"/favoritos/{CHOPERA}", data={"favorite": "true"}, headers={"X-Requested-With": "fetch"})
    assert r.status_code == 204
    page = client.get("/reservar/centros").text
    assert page.index("La Chopera") < page.index("Aluche")  # favoritos primero
    assert f'href="/reservar/c/{CHOPERA}"' in page


def test_center_page_groups_classes_and_free_use(client, settings):
    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    page = client.get(f"/reservar/c/{CHOPERA}").text
    assert page.index("Clases abiertas") < page.index("Actividades en sala") < page.index("Pilates")
    assert page.index("Pilates") < page.index("Uso libre") < page.index("Sala multitrabajo")
    assert "turnos?o=clases%7CActividades%20en%20sala%7CPilates" in page
    # Sin atajos: el bloque está oculto (la estrella lo muestra sin recargar) y se explica cómo añadirlos
    assert '<section id="shortcuts" hidden>' in page
    assert 'id="shortcut-hint" >' in page or 'id="shortcut-hint">' in page


def test_center_page_shows_every_activity_as_a_card(client, settings):
    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    page = client.get(f"/reservar/c/{CHOPERA}").text
    # Sin desplegables: todo a la vista, con separadores por sección y categoría
    assert "<details" not in page
    assert 'class="section-sep">Clases abiertas' in page and 'class="cat-title">Actividades en sala' in page
    # Una tarjeta por actividad que se pulsa entera (no un enlace): lleva a los turnos
    assert page.count('class="card tcard is-click"') == 2  # Pilates y Sala multitrabajo
    assert 'data-href="/reservar/c/30/turnos?o=clases%7CActividades%20en%20sala%7CPilates"' in page


def test_shortcuts_show_on_top_of_the_center(client, settings):
    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    r = client.post(f"/reservar/c/{CHOPERA}/atajo", data={"o": PILATES.key, "on": "true"},
                    headers={"X-Requested-With": "fetch"})
    assert r.status_code == 204
    page = client.get(f"/reservar/c/{CHOPERA}").text
    assert page.index("Tus atajos") < page.index("Pilates") < page.index("Clases abiertas")
    # Una oferta que no está en el catálogo del centro no se guarda
    client.post(f"/reservar/c/{CHOPERA}/atajo", data={"o": "clases||Yoga", "on": "true"})
    assert "Yoga" not in client.get(f"/reservar/c/{CHOPERA}").text


def test_center_without_catalog_asks_to_bring_it(client, settings, monkeypatch):
    from src.api.routers import booking

    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    page = client.get("/reservar/c/1").text
    assert "Traer actividades" in page

    def failing(*_args):
        raise portal.PortalError("Problema de red al abrir el portal (ERR_X).")

    monkeypatch.setattr(booking.core_catalog, "refresh_catalog", failing)
    assert client.post("/reservar/c/1/actualizar").headers["location"] == "/reservar/c/1"
    assert "No se pudo actualizar" in client.get("/reservar/c/1").text


def test_unknown_center_or_offer_goes_back(client, settings):
    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    assert client.get("/reservar/c/999").headers["location"] == "/reservar/centros"
    assert client.get(f"/reservar/c/{CHOPERA}/turnos?o=clases||Yoga").headers["location"] == f"/reservar/c/{CHOPERA}"
    assert client.get(f"/reservar/c/{CHOPERA}/turnos?o=basura").headers["location"] == f"/reservar/c/{CHOPERA}"
    r = book(client, settings, offer=Offer("clases", "", "Padel"))
    assert r.headers["location"] == f"/reservar/c/{CHOPERA}"


def test_refresh_centers_shows_portal_error(client, monkeypatch):
    from src.api.routers import booking

    setup_house(client)
    create_profile(client)

    def failing(*_args):
        raise portal.PortalError("Problema de red al abrir el portal (ERR_X).")

    monkeypatch.setattr(booking.core_catalog, "refresh_centers", failing)
    r = client.post("/reservar/centros/actualizar")
    assert r.headers["location"] == "/reservar/centros"
    assert "No se pudo actualizar" in client.get("/reservar/centros").text


def test_slots_page_shows_status_and_links(client, settings):
    from datetime import time

    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    day = (datetime.now(settings.zone) + timedelta(days=1)).date()
    conn = connect(settings.data_dir)
    slots_repo.replace_days(conn, SALA.key, CHOPERA, [day], [
        slots_repo.StoredSlot(day, time(19), "SALA", 0, 10, False),
        slots_repo.StoredSlot(day, time(20), "SALA", 4, 10, True),
    ], datetime.now(settings.zone))
    conn.commit(); conn.close()

    page = client.get(slots_url(CHOPERA, SALA, day)).text
    assert "0/10 plazas" in page and "4/10 plazas" in page
    assert (f"programar?o=uso_libre%7C%7CSala%20multitrabajo&amp;dia={day.isoformat()}&amp;hora=20:00"
            "&amp;actividad=SALA") in page
    # Los turnos de otra oferta del mismo centro no se mezclan
    assert "plazas" not in client.get(slots_url(CHOPERA, PILATES, day)).text


def test_full_slot_offers_observe_first(client, settings):
    from datetime import time

    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    day = (datetime.now(settings.zone) + timedelta(days=1)).date()
    conn = connect(settings.data_dir)
    slots_repo.replace_days(conn, SALA.key, CHOPERA, [day], [slots_repo.StoredSlot(day, time(19), "SALA", 0, 10, False)],
                            datetime.now(settings.zone))
    conn.commit(); conn.close()

    page = client.get(f"/reservar/c/{CHOPERA}/programar?o={SALA.key}&dia={day.isoformat()}&hora=19:00&actividad=SALA").text
    # Completo: la única acción es observar; se elige qué hacer si se libera
    assert '<input type="hidden" name="mode" value="observar">' in page
    assert "Observar el turno" in page and 'name="on_free"' in page
    assert "Reservar ahora" not in page and 'name="fallback_watch"' not in page


def test_unknown_slot_goes_back_to_week(client, settings):
    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    r = client.get(f"/reservar/c/{CHOPERA}/programar?o={SALA.key}&dia=2030-01-01&hora=19:00")
    assert r.headers["location"].startswith(f"/reservar/c/{CHOPERA}/turnos?o=")


def test_class_booking_is_stored_with_its_offer(client, settings):
    setup_house(client)
    create_profile(client)
    r = book(client, settings, days=1, free=0, offer=PILATES, mode="observar")
    assert r.headers["location"] == "/reservas"
    conn = connect(settings.data_dir)
    (offer,) = conn.execute("SELECT offer FROM jobs").fetchone()
    conn.close()
    assert offer == PILATES.key
    page = client.get("/reservas").text
    assert "Pilates" in page and "La Chopera" in page


def test_pwa_files_are_served(client):
    assert client.get("/manifest.webmanifest").headers["content-type"].startswith("application/manifest+json")
    assert client.get("/sw.js").status_code == 200
    assert client.get("/static/icon-192.png").status_code == 200


def test_messages_say_what_will_happen(client, settings, monkeypatch):
    """Planificar (aún no abre) no es lo mismo que reservar ya (está abierto) ni que observar."""
    started = []

    class FakeWorker:
        def start_booking(self, job_id):
            started.append(job_id)

    monkeypatch.setattr("src.api.routers.booking.current_worker", lambda: FakeWorker())
    setup_house(client)
    create_profile(client)

    book(client, settings, days=4)  # abre dentro de unos días
    page = client.get("/reservas").text
    assert "Reserva planificada para el" in page and "cuando abra el turno" in page
    assert "Planificada" in page and "Se reservará en cuanto abra" in page
    assert started == []  # la lanza el programador un minuto antes de abrir

    book(client, settings, days=1)  # ya está abierto: se reserva ahora mismo
    assert "Reservando ahora" in client.get("/reservas").text
    assert started == [2]

    book(client, settings, days=1, free=0, at="20:00", mode="observar")
    assert "Vigilando el turno" in client.get("/reservas").text
    assert started == [2]


def test_profile_asks_for_the_madrid_movil_email(client):
    setup_house(client)
    page = client.get("/perfiles/nuevo").text
    assert "Email del portal" in page and "app Madrid Móvil" in page and 'class="info-btn"' in page
    r = client.post("/perfiles/nuevo", data={"display_name": "Alicia", "color": "#0f766e",
                                             "portal_username": "alicia", "portal_password": "x"})
    assert r.status_code == 400 and "Pon el email con el que entras en Madrid Móvil" in r.text


def test_center_list_explains_the_first_sync(client, settings):
    setup_house(client)
    create_profile(client)
    page = client.get("/reservar/centros").text
    assert "Sincronizar con el portal" in page and "solo hace falta una vez" in page
    seed_centers(settings)
    page = client.get("/reservar/centros").text
    assert "Sincronizar con el portal" not in page
    assert 'class="icon-btn refresh-btn"' in page and page.index("refresh-btn") < page.index("center-list")


# --- confirmar según el estado del turno, duplicados y respaldo ------------------------------

def confirm_page(client, day, at="19:00", offer=SALA):
    return client.get(f"/reservar/c/{CHOPERA}/programar?" + urlencode(
        {"o": offer.key, "dia": day.isoformat(), "hora": at, "actividad": "SALA"}))


def test_free_slot_offers_to_book_now_with_fallback_checked(client, settings):
    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    day = (datetime.now(settings.zone) + timedelta(days=1)).date()
    seed_slot(settings, day, free=4)
    page = confirm_page(client, day).text
    assert '<input type="hidden" name="mode" value="reservar">' in page
    assert "Reservar ahora" in page and 'name="on_free"' not in page
    assert 'name="fallback_watch" value="true" checked' in page
    assert "si no lo cubre, con el monedero" in page


def test_unopened_slot_is_planned_and_cannot_be_observed(client, settings):
    setup_house(client)
    create_profile(client)
    r = book(client, settings, days=4, mode="observar")
    assert r.status_code == 400 and "aún no ha abierto" in r.text
    page_text = confirm_page(client, (datetime.now(settings.zone) + timedelta(days=4)).date()).text
    assert "Planificar reserva" in page_text and "abre " in page_text


def test_slot_that_changed_shows_the_new_choice(client, settings):
    setup_house(client)
    create_profile(client)
    r = book(client, settings, days=1, free=0, mode="reservar")  # se llenó mientras se miraba
    assert r.status_code == 400
    assert "se ha llenado" in r.text and '<input type="hidden" name="mode" value="observar">' in r.text


def test_same_slot_cannot_be_programmed_twice(client, settings):
    setup_house(client)
    create_profile(client)
    assert book(client, settings, days=4).headers["location"] == "/reservas"
    r = book(client, settings, days=4)
    assert r.headers["location"] == "/reservas"
    assert "Ya tenías ese turno programado" in client.get("/reservas").text
    conn = connect(settings.data_dir)
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
    conn.close()
    # La pantalla de confirmar ya lo dice y no deja programarlo
    page = confirm_page(client, (datetime.now(settings.zone) + timedelta(days=4)).date()).text
    assert "Ya tienes este turno programado" in page and "Planificar reserva" not in page
    # Y en la lista de turnos sale como programado
    day = (datetime.now(settings.zone) + timedelta(days=4)).date()
    assert "Programado" in client.get(slots_url(CHOPERA, SALA, day)).text


def test_fallback_watch_is_stored_as_chosen(client, settings):
    setup_house(client)
    create_profile(client)
    book(client, settings, days=4, fallback_watch="true")
    book(client, settings, days=5)  # casilla desmarcada: no llega en el formulario
    conn = connect(settings.data_dir)
    assert [r[0] for r in conn.execute("SELECT fallback_watch FROM jobs ORDER BY id")] == [1, 0]
    conn.close()


def test_past_slots_of_today_are_hidden(client, settings):
    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    today = datetime.now(settings.zone).date()
    seed_slot(settings, today, at="00:00", free=4)
    page = client.get(slots_url(CHOPERA, SALA, today)).text
    assert "Ya no quedan turnos hoy" in page and "00:00" not in page


def test_profile_can_turn_off_paying_with_the_wallet(client, settings):
    setup_house(client)
    create_profile(client)
    assert 'name="monedero" value="true" checked' in client.get("/perfil").text
    client.post("/perfil/pago", data={})
    page = client.get("/perfil").text
    assert 'name="monedero" value="true" checked' not in page and "Solo con abono" in page
    day = (datetime.now(settings.zone) + timedelta(days=4)).date()
    seed_centers(settings)
    seed_slot(settings, day)
    assert "Solo con abono" in confirm_page(client, day).text


def test_edit_profile_name_and_color(client, settings):
    setup_house(client)
    create_profile(client, "Alicia")
    page = client.get("/perfiles/1/editar").text
    assert 'value="Alicia"' in page and "Guardar cambios" in page

    r = client.post("/perfiles/1/editar", data={
        "display_name": "Ali", "color": "#1d4ed8", "portal_username": "alicia@example.com", "portal_password": "",
    })
    assert r.status_code == 303 and r.headers["location"] == "/perfil"
    conn = connect(settings.data_dir)
    row = conn.execute("SELECT display_name, color, portal_password_enc FROM profiles WHERE id = 1").fetchone()
    conn.close()
    assert (row["display_name"], row["color"]) == ("Ali", "#1d4ed8")
    # Sin contraseña nueva se queda la que había
    assert crypto.decrypt(settings, row["portal_password_enc"]) == PORTAL_PASSWORD


def test_edit_profile_rejects_name_of_another_profile(client, settings):
    setup_house(client)
    create_profile(client, "Alicia")
    create_profile(client, "Pareja")
    r = client.post("/perfiles/2/editar", data={
        "display_name": "Alicia", "color": "#1d4ed8", "portal_username": "pareja@example.com",
    })
    assert r.status_code == 400 and "Ya hay un perfil con ese nombre" in r.text
    # Guardar sin cambiar el nombre no choca consigo mismo
    r = client.post("/perfiles/2/editar", data={
        "display_name": "Pareja", "color": "#1d4ed8", "portal_username": "pareja@example.com",
    })
    assert r.status_code == 303


def test_edit_profile_credentials_reset_connection_and_session(client, settings):
    from src.db import profiles as profiles_repo
    from src.portal.browser import session_file

    setup_house(client)
    create_profile(client, "Alicia")
    conn = connect(settings.data_dir)
    profiles_repo.set_portal_status(conn, 1, "ok", "Sesión iniciada")
    conn.commit()
    state = session_file(settings, 1)
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text("{}")

    # Solo contraseña: la sesión guardada sigue valiendo, pero hay que volver a probar
    client.post("/perfiles/1/editar", data={
        "display_name": "Alicia", "color": "#0f766e", "portal_username": "alicia@example.com",
        "portal_password": "nueva-789",
    })
    profile = profiles_repo.get_profile(conn, 1)
    assert profile.portal_status == "sin_probar" and state.exists()
    assert crypto.decrypt(settings, profiles_repo.get_portal_password_enc(conn, 1)) == "nueva-789"

    # Otro email: la sesión era de la otra cuenta y se borra
    client.post("/perfiles/1/editar", data={
        "display_name": "Alicia", "color": "#0f766e", "portal_username": "otra@example.com",
    })
    assert profiles_repo.get_profile(conn, 1).portal_username == "otra@example.com"
    assert not state.exists()
    conn.close()


def test_edit_profile_credentials_wait_for_running_booking(client, settings):
    from src.core.booking import profile_lock

    setup_house(client)
    create_profile(client, "Alicia")
    lock = profile_lock(1)
    lock.acquire()
    try:
        r = client.post("/perfiles/1/editar", data={
            "display_name": "Alicia", "color": "#0f766e", "portal_username": "otra@example.com",
        })
        assert r.status_code == 400 and "haciendo una reserva" in r.text
        # Nombre y color sí se pueden cambiar
        r = client.post("/perfiles/1/editar", data={
            "display_name": "Ali", "color": "#0f766e", "portal_username": "alicia@example.com",
        })
        assert r.status_code == 303
    finally:
        lock.release()


# --- reserva semanal y calendario --------------------------------------------------

def _rows(settings, query):
    conn = connect(settings.data_dir)
    try:
        return [tuple(r) for r in conn.execute(query).fetchall()]
    finally:
        conn.close()


def test_confirm_page_offers_to_repeat_every_week(client, settings):
    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    day = (datetime.now(settings.zone) + timedelta(days=3)).date()
    seed_slot(settings, day)
    page = confirm_page(client, day).text
    weekday = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"][day.weekday()]
    assert 'name="repeat" value="true"' in page
    assert f"Repetir cada {weekday} a las 19:00" in page


def test_booking_with_repeat_creates_the_weekly_series(client, settings):
    setup_house(client)
    create_profile(client)
    r = book(client, settings, days=3, repeat="true")
    assert r.headers["location"] == "/reservas"
    (rule,) = _rows(settings, "SELECT id, weekday, time, activity, fallback_watch, active FROM recurrences")
    day = (datetime.now(settings.zone) + timedelta(days=3)).date()
    assert rule[1:] == (day.weekday(), "19:00", "SALA", 0, 1)  # sin la casilla de vigilar, no vigila
    assert _rows(settings, "SELECT recurrence_id FROM jobs") == [(rule[0],)]
    assert "Se repite cada" in client.get("/reservas").text

    # Repetir el mismo turno otra vez no crea otra serie (y el turno ya está programado)
    book(client, settings, days=3, repeat="true")
    assert len(_rows(settings, "SELECT id FROM recurrences")) == 1


def test_already_planned_slot_can_become_weekly(client, settings):
    setup_house(client)
    create_profile(client)
    book(client, settings, days=3)
    day = (datetime.now(settings.zone) + timedelta(days=3)).date()
    page = confirm_page(client, day).text
    assert "Ya tienes este turno programado" in page and "/reservar/c/30/repetir" in page

    r = client.post(f"/reservar/c/{CHOPERA}/repetir", data={
        "o": SALA.key, "slot_date": day.isoformat(), "slot_time": "19:00", "activity": "SALA"})
    assert r.headers["location"] == "/reservas/calendario"
    (rule_id,) = _rows(settings, "SELECT id FROM recurrences")[0]
    assert _rows(settings, "SELECT recurrence_id FROM jobs") == [(rule_id,)]
    assert "Se repite cada" in confirm_page(client, day).text


def test_calendar_shows_jobs_and_next_weeks_of_the_series(client, settings):
    setup_house(client)
    create_profile(client)
    book(client, settings, days=3, repeat="true")
    day = (datetime.now(settings.zone) + timedelta(days=3)).date()

    page = client.get(f"/reservas/calendario?dia={day.isoformat()}").text
    assert "Sala multitrabajo" in page and "Planificada" in page
    assert "Cancelar esta semana" in page
    assert "Dejar de repetir" in page

    # Dentro de dos semanas todavía no hay job: el calendario lo muestra como «Se planificará»
    later = day + timedelta(days=14)
    page = client.get(f"/reservas/calendario?mes={later:%Y-%m}&dia={later.isoformat()}").text
    assert "Se planificará" in page and "Saltar esta semana" in page

    # Saltar esa semana: deja de verse y la serie no la creará
    (rule_id,) = _rows(settings, "SELECT id FROM recurrences")[0]
    r = client.post(f"/reservas/semanal/{rule_id}/saltar", data={"dia": later.isoformat(), "volver": "/reservas/calendario"})
    assert r.headers["location"] == "/reservas/calendario"
    assert ("cancelado",) in _rows(settings, "SELECT status FROM jobs")
    page = client.get(f"/reservas/calendario?mes={later:%Y-%m}&dia={later.isoformat()}").text
    assert "Se planificará" not in page


def test_calendar_month_navigation_and_bad_month(client, settings):
    setup_house(client)
    create_profile(client)
    assert client.get("/reservas/calendario?mes=2027-01").status_code == 200
    page = client.get("/reservas/calendario?mes=2026-12").text
    assert "diciembre 2026" in page and "mes=2027-01" in page and "mes=2026-11" in page
    assert client.get("/reservas/calendario?mes=basura").status_code == 200


def test_stop_weekly_series(client, settings):
    setup_house(client)
    create_profile(client)
    book(client, settings, days=3, repeat="true")
    (rule_id,) = _rows(settings, "SELECT id FROM recurrences")[0]
    r = client.post(f"/reservas/semanal/{rule_id}/parar", data={})
    assert r.headers["location"] == "/reservas/calendario"
    assert _rows(settings, "SELECT active FROM recurrences") == [(0,)]
    # El job de esta semana sigue planificado
    assert _rows(settings, "SELECT status FROM jobs") != [("cancelado",)]


def test_weekly_series_of_another_profile_cannot_be_touched(client, settings):
    setup_house(client)
    create_profile(client)
    book(client, settings, days=3, repeat="true")
    create_profile(client, "Novio")  # pasa a ser el perfil elegido
    r = client.post("/reservas/semanal/1/parar", data={})
    assert r.status_code == 303
    assert _rows(settings, "SELECT active FROM recurrences") == [(1,)]


# --- moverse entre semanas al reservar ---------------------------------------------

def test_slots_page_moves_between_weeks(client, settings):
    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    today = datetime.now(settings.zone).date()
    page = client.get(slots_url(CHOPERA, SALA)).text
    assert "Semana anterior" not in page  # la primera semana empieza hoy: no hay flecha hacia atrás
    next_day = today + timedelta(days=7)
    assert f"dia={next_day.isoformat()}" in page and "Semana siguiente" in page
    assert 'type="date" name="dia"' in page

    # Dentro de tres semanas: un turno sin abrir se puede planificar para la apertura
    far = today + timedelta(days=17)
    seed_slot(settings, far)
    page = client.get(slots_url(CHOPERA, SALA, far)).text
    assert 'aria-current="date"' in page and f"dia={far.isoformat()}&amp;hora=19:00" in page
    assert f"dia={(today + timedelta(days=14)).isoformat()}" in page  # flecha a la semana anterior
    r = book(client, settings, days=17)
    assert r.headers["location"] == "/reservas"
    conn = connect(settings.data_dir)
    (status,) = conn.execute("SELECT status FROM jobs").fetchone()
    conn.close()
    assert status == "esperando_apertura"


def test_refresh_asks_the_portal_for_the_chosen_week(client, settings, monkeypatch):
    setup_house(client)
    create_profile(client)
    seed_centers(settings)
    asked = []
    monkeypatch.setattr("src.api.routers.booking.core_slots.refresh_slots",
                        lambda conn, s, pid, target, days, now: asked.append(days) or True)
    far = datetime.now(settings.zone).date() + timedelta(days=10)
    client.post(f"/reservar/c/{CHOPERA}/turnos/huecos", data={"o": SALA.key, "dia": far.isoformat()},
                headers={"X-Requested-With": "fetch"})
    assert far in asked[0] and len(asked[0]) == 7
