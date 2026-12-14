"""Centros y lo que ofrece cada uno, y cómo llegar a los turnos de una oferta. Solo lectura.

Ruta en el portal (verificada 2026-12-14, solo navegando):

    Home → «Centros deportivos municipales» › <centro>    → /DeportesWeb/Centro?token=…
         → sección › [categoría ›] tarjeta                  → AltaEventos?token=… con el centro ya elegido

Pulsar una categoría sustituye las tarjetas del centro por sus actividades (UpdatePanel, misma URL).
"""

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Locator, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from src.config import Settings
from src.offers import SECTIONS, Offer, Target
from src.portal import selectors as sel
from src.portal.auth import session_is_valid
from src.portal.browser import describe_error, goto, open_context, session_file
from src.portal.errors import PortalError, SessionExpired

# Tras pulsar una categoría, el portal tarda en sustituir las tarjetas (postback parcial)
SUBMENU_TIMEOUT_MS = 20_000


@dataclass(frozen=True)
class PortalCenter:
    portal_id: int  # facility_code
    name: str


# --- lectura del HTML ----------------------------------------------------------

def _unescape(js_string: str) -> str:
    return re.sub(r"\\(.)", r"\1", js_string)


def parse_home_centers(html: str) -> list[PortalCenter]:
    """Centros de la Home, en el orden del portal (sin repetir)."""
    seen: dict[int, PortalCenter] = {}
    for code, name in sel.HOME_FACILITY_BINDING.findall(html):
        center = PortalCenter(int(code), _unescape(name).strip())
        if center.name and center.portal_id not in seen:
            seen[center.portal_id] = center
    return list(seen.values())


def parse_menu_kinds(html: str) -> dict[str, str]:
    """Título de cada tarjeta del centro → "submenu" (categoría) o "menu" (lleva a otra página)."""
    return {
        _unescape(title).strip(): "submenu" if kind == "Submenu" else "menu"
        for _code, title, _type, kind in sel.CENTER_MENU_BINDING.findall(html)
    }


@dataclass(frozen=True)
class MenuEntry:
    section: str  # clave de offers.SECTIONS
    title: str
    is_category: bool  # hay que abrirla para ver sus actividades


def menu_entries(sections: list[dict], kinds: dict[str, str]) -> list[MenuEntry]:
    """Tarjetas reservables de la página del centro, en el orden del portal.

    Solo las secciones de offers.SECTIONS; sin las tarjetas globales («Oferta de …»).
    """
    if not kinds:
        raise PortalError("No reconozco el menú del centro: puede que el portal haya cambiado.")
    by_title = {title: key for key, title in SECTIONS.items()}
    return [
        MenuEntry(by_title[section["title"]], card, kinds.get(card) == "submenu")
        for section in sections
        if section["title"] in by_title
        for card in section["cards"]
        if not sel.GLOBAL_CARD.search(card)
    ]


# --- navegación ------------------------------------------------------------------

def _card(scope: Locator, title: str) -> Locator:
    return scope.locator(f"{sel.MENU_CARD}:has(h4[title={json.dumps(title)}])")


def _section(page: Page, title: str, within: str = "") -> Locator:
    """La sección con ese título (en la página del centro, within = sel.CENTER_SECTIONS)."""
    return page.locator(f"{within} {sel.SECTION}".strip()).filter(
        has=page.locator(sel.SECTION_TITLE, has_text=re.compile(rf"^\s*{re.escape(title)}\s*$"))
    )


def open_center_page(page: Page, center_name: str) -> None:
    """Desde la Home, pulsa el centro y espera a su página."""
    card = _card(_section(page, sel.HOME_CENTERS_SECTION_TITLE), center_name)
    if card.count() == 0:
        raise PortalError(f"«{center_name}» ya no aparece entre los centros del portal.")
    card.first.click()
    page.wait_for_url(re.compile(re.escape(sel.CENTER_PAGE_PATH)))
    page.locator(sel.CENTER_SECTIONS).wait_for()
    page.wait_for_load_state("networkidle")


def _open_category(page: Page, section_key: str, category: str) -> None:
    card = _card(_section(page, SECTIONS[section_key], sel.CENTER_SECTIONS), category)
    if card.count() == 0:
        raise PortalError(f"El centro ya no ofrece «{category}».")
    card.first.click()
    page.locator(sel.SUBMENU_TITLE, has_text=re.compile(rf"^\s*{re.escape(category)}\s*$")).wait_for(
        timeout=SUBMENU_TIMEOUT_MS
    )
    page.wait_for_load_state("networkidle")


def _back_to_sections(page: Page, center_name: str) -> None:
    """Vuelve de una categoría a las secciones del centro (si el botón no sirve, entra de nuevo)."""
    try:
        page.locator(sel.SUBMENU_BACK).first.click()
        page.locator(sel.SECTION_TITLE).first.wait_for(timeout=SUBMENU_TIMEOUT_MS)
        page.wait_for_load_state("networkidle")
    except PlaywrightTimeoutError:
        goto(page, sel.HOME_URL)
        open_center_page(page, center_name)


def open_target(page: Page, target: Target) -> None:
    """Desde la Home, llega a los turnos de la oferta en ese centro."""
    open_center_page(page, target.center_name)
    offer = target.offer
    if offer.category:
        _open_category(page, offer.section, offer.category)
        scope = page.locator(sel.CENTER_SECTIONS)
    else:
        scope = _section(page, SECTIONS[offer.section], sel.CENTER_SECTIONS)
    card = _card(scope, offer.card)
    if card.count() == 0:
        raise PortalError(f"El centro ya no ofrece «{offer.title}».")
    card.first.click()
    # Verificado: llega a AltaEventos con el centro elegido. Si algún día saliera la lista de
    # centros (como al entrar por servicio desde la Home), se elige el centro por su id.
    page.locator(f"{sel.SLOTS_DATEPICKER}, {sel.CENTER_CARD}").first.wait_for(state="attached")
    if page.locator(sel.SLOTS_DATEPICKER).count() == 0:
        open_center(page, target.center_id)
    page.wait_for_load_state("networkidle")


def open_center(page: Page, portal_id: int) -> None:
    """En la lista de centros de AltaEventos (si aparece), pulsa el centro y espera al calendario."""
    card = page.locator(sel.CENTER_CARD_BY_ID.format(portal_id=portal_id))
    if card.count() == 0:
        raise PortalError("Ese polideportivo ya no aparece en la lista del portal.")
    card.first.click()
    page.locator(sel.SLOTS_DATEPICKER).wait_for()
    page.wait_for_load_state("networkidle")


def read_center_offers(page: Page, center_name: str) -> list[Offer]:
    """En la página del centro: todas las ofertas reservables, abriendo cada categoría de clases."""
    sections = page.locator(f"{sel.CENTER_SECTIONS} {sel.SECTION}").evaluate_all(sel.READ_CENTER_SECTIONS_JS)
    entries = menu_entries(sections, parse_menu_kinds(page.content()))
    pending = sum(e.is_category for e in entries)
    offers: list[Offer] = []
    for entry in entries:
        if not entry.is_category:
            offers.append(Offer(entry.section, "", entry.title))
            continue
        _open_category(page, entry.section, entry.title)
        titles = page.locator(f"{sel.CENTER_SECTIONS} {sel.MENU_CARD} h4[title]").evaluate_all(
            "els => els.map(h => h.getAttribute('title').trim())"
        )
        offers.extend(Offer(entry.section, entry.title, t) for t in titles if t and not sel.GLOBAL_CARD.search(t))
        pending -= 1
        if pending:
            _back_to_sections(page, center_name)
    return list(dict.fromkeys(offers))


# --- puntos de entrada (abren el navegador) ------------------------------------------

def fetch_centers(settings: Settings, profile_id: int) -> list[PortalCenter]:
    """Centros deportivos municipales de la Home. Lanza SessionExpired si la sesión no vale."""
    with _home(settings, profile_id) as page:
        centers = parse_home_centers(page.content())
    if not centers:
        raise PortalError("El portal no devolvió ningún centro.")
    return centers


def fetch_catalog(settings: Settings, profile_id: int, center_name: str) -> list[Offer]:
    """Ofertas reservables de un centro. Lanza SessionExpired si la sesión no vale."""
    with _home(settings, profile_id) as page:
        open_center_page(page, center_name)
        offers = read_center_offers(page, center_name)
    if not offers:
        raise PortalError(f"El portal no muestra nada reservable en «{center_name}».")
    return offers


@contextmanager
def _home(settings: Settings, profile_id: int) -> Iterator[Page]:
    """Navegador con la sesión del perfil, en la Home. Traduce los errores de Playwright."""
    state = session_file(settings, profile_id)
    if not state.exists():
        raise SessionExpired("No hay sesión guardada para este perfil.")
    try:
        with open_context(settings, state) as context:
            page = context.new_page()
            if not session_is_valid(page):  # deja la página en Home
                raise SessionExpired("La sesión guardada ha caducado.")
            yield page
    except PlaywrightError as exc:
        raise PortalError(describe_error(exc)) from None
