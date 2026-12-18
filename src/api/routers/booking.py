"""Pantalla "Reservar", como en el portal: centro → oferta (clase o uso libre) → turno → confirmar.

    /reservar                               abre el centro principal del perfil (o la lista si no hay)
    /reservar/centros                       elegir centro (favoritos arriba)
    /reservar/centros/actualizar               traer la lista de centros del portal
    /reservar/c/{centro}                    atajos del perfil + clases abiertas y uso libre del centro
    /reservar/c/{centro}/actualizar            traer del portal lo que ofrece el centro
    /reservar/c/{centro}/principal             usarlo como centro principal
    /reservar/c/{centro}/atajo                 añadir o quitar una oferta de los atajos
    /reservar/c/{centro}/turnos?o=…&dia=…   semana (7 días desde hoy, o los siguientes con las flechas) y turnos
    /reservar/c/{centro}/turnos/huecos         traer del portal los turnos de la semana del día elegido
    /reservar/c/{centro}/programar?o=…      reservar u observar un turno (y, si se pide, cada semana)
    /reservar/c/{centro}/repetir               repetir cada semana un turno que ya estaba programado

La oferta va en `o` (src/offers.py, Offer.key) y tiene que estar en el catálogo guardado del centro.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import Response

from src import portal
from src.api.deps import CurrentProfile, HouseConn, SettingsDep, redirect
from src.api.forms import BookingForm
from src.api.templating import flash, render
from src.core import booking as core_booking
from src.core import catalog as core_catalog
from src.core import slots as core_slots
from src.core.prefetch import schedule_prefetch
from src.db import catalog as catalog_repo
from src.db import centers as centers_repo
from src.db import jobs as jobs_repo
from src.db import recurrences as recurrences_repo
from src.db import slots as slots_repo
from src.offers import SECTION_LABELS, SECTIONS, Offer
from src.worker.scheduler import current_worker

router = APIRouter(prefix="/reservar")


def _is_fetch(request: Request) -> bool:
    return request.headers.get("x-requested-with") == "fetch"


# --- inicio y centros ----------------------------------------------------------------

@router.get("")
def start(conn: HouseConn, profile: CurrentProfile, settings: SettingsDep) -> Response:
    # Mientras se elige, se van trayendo los turnos de los atajos del perfil
    if profile.portal_status == "ok":
        schedule_prefetch(settings, profile.id)
    home = centers_repo.home_center(conn, profile.id)
    return redirect(f"/reservar/c/{home.portal_id}" if home else "/reservar/centros")


@router.get("/centros")
def pick_center(request: Request, conn: HouseConn, profile: CurrentProfile) -> Response:
    home = centers_repo.home_center(conn, profile.id)
    return render(
        request,
        "book_centers.html",
        profile=profile,
        nav="reservar",
        centers=centers_repo.list_centers(conn, profile.id),
        home_id=home.portal_id if home else None,
        updated_at=centers_repo.last_updated(conn),
    )


@router.post("/centros/actualizar")
def refresh_center_list(request: Request, conn: HouseConn, profile: CurrentProfile, settings: SettingsDep) -> Response:
    # Síncrono a propósito: abre el navegador, lee la Home y lo cierra (unos 10 s)
    try:
        count = core_catalog.refresh_centers(conn, settings, profile.id)
        flash(request, f"Lista actualizada: {count} centros.")
    except portal.PortalError as exc:
        flash(request, f"No se pudo actualizar: {exc}")
    return redirect("/reservar/centros")


# --- un centro: atajos y catálogo ----------------------------------------------------------

@dataclass
class SectionView:
    key: str
    label: str
    direct: list[Offer] = field(default_factory=list)  # tarjetas que llevan directas a los turnos
    categories: dict[str, list[Offer]] = field(default_factory=dict)  # categoría → actividades

    @property
    def empty(self) -> bool:
        return not self.direct and not self.categories


def group_catalog(offers: list[Offer]) -> list[SectionView]:
    sections = {key: SectionView(key, SECTION_LABELS[key]) for key in SECTIONS}
    for offer in offers:
        section = sections[offer.section]
        if offer.category:
            section.categories.setdefault(offer.category, []).append(offer)
        else:
            section.direct.append(offer)
    return [s for s in sections.values() if not s.empty]


@router.get("/c/{center_id:int}")
def center_page(request: Request, conn: HouseConn, profile: CurrentProfile, center_id: int) -> Response:
    center = centers_repo.get_center(conn, center_id)
    if center is None:
        return redirect("/reservar/centros")
    offers = catalog_repo.list_catalog(conn, center_id)
    shortcuts = [o for _, o in catalog_repo.list_shortcuts(conn, profile.id, center_id)]
    if offers:
        shortcuts = [o for o in shortcuts if o in offers]
    home = centers_repo.home_center(conn, profile.id)
    return render(
        request,
        "book_center.html",
        profile=profile,
        nav="reservar",
        center=center,
        is_home=home is not None and home.portal_id == center_id,
        shortcuts=shortcuts,
        shortcut_keys={o.key for o in shortcuts},
        offer_count=len(offers),
        sections=group_catalog(offers),
        fetched_at=catalog_repo.fetched_at(conn, center_id),
    )


@router.post("/c/{center_id:int}/actualizar")
def refresh_catalog(
    request: Request, conn: HouseConn, profile: CurrentProfile, settings: SettingsDep, center_id: int
) -> Response:
    # Síncrono: abre cada categoría del centro en el portal (20–40 s)
    try:
        count = core_catalog.refresh_catalog(conn, settings, profile.id, center_id)
        flash(request, f"Actividades actualizadas: {count}.")
    except portal.PortalError as exc:
        flash(request, f"No se pudo actualizar: {exc}")
    return redirect(f"/reservar/c/{center_id}")


@router.post("/c/{center_id:int}/principal")
def make_home(request: Request, conn: HouseConn, profile: CurrentProfile, center_id: int) -> Response:
    center = centers_repo.get_center(conn, center_id)
    if center is not None:
        centers_repo.set_home_center(conn, profile.id, center_id)
        conn.commit()
        flash(request, f"{center.name} es ahora tu centro principal.")
    return redirect(f"/reservar/c/{center_id}")


@router.post("/c/{center_id:int}/atajo")
def toggle_shortcut(
    request: Request,
    conn: HouseConn,
    profile: CurrentProfile,
    center_id: int,
    o: Annotated[str, Form()],
    on: Annotated[bool, Form()],
    next: Annotated[str, Form()] = "",
) -> Response:
    offer = _offer(conn, center_id, o)
    if offer is not None:
        catalog_repo.set_shortcut(conn, profile.id, center_id, offer, on)
        conn.commit()
    if _is_fetch(request):
        return Response(status_code=204)
    return redirect(next if next.startswith("/reservar/") else f"/reservar/c/{center_id}")


def _offer(conn, center_id: int, key: str) -> Offer | None:
    """La oferta de la URL, solo si está en el catálogo guardado del centro."""
    try:
        offer = Offer.parse(key)
    except ValueError:
        return None
    return offer if catalog_repo.has_offer(conn, center_id, offer) else None


# --- semana y turnos de una oferta -------------------------------------------------------

@router.get("/c/{center_id:int}/turnos")
def pick_slot(
    request: Request,
    conn: HouseConn,
    profile: CurrentProfile,
    settings: SettingsDep,
    center_id: int,
    o: Annotated[str, Query()] = "",
    dia: Annotated[date | None, Query()] = None,
) -> Response:
    center = centers_repo.get_center(conn, center_id)
    offer = _offer(conn, center_id, o)
    if center is None or offer is None:
        return redirect(f"/reservar/c/{center_id}" if center else "/reservar/centros")

    now = datetime.now(settings.zone)
    today = now.date()
    days = core_slots.week_of(today, dia)
    selected = dia if dia in days else days[0]
    last = core_slots.last_bookable_day(today)
    slots = core_slots.get_slots(conn, settings, offer, center_id, days, now)
    day_slots = [s for s in slots if s.day == selected]
    return render(
        request,
        "book_slots.html",
        profile=profile,
        nav="reservar",
        center=center,
        offer=offer,
        is_shortcut=offer in [s for _, s in catalog_repo.list_shortcuts(conn, profile.id, center_id)],
        days=days,
        selected=selected,
        day_slots=[s for s in day_slots if s.status != "pasado"],
        past_count=sum(1 for s in day_slots if s.status == "pasado"),
        planned=_planned_slots(conn, profile.id, center_id, offer, settings),
        free_by_day={d: sum(1 for s in slots if s.day == d and s.status == "libre") for d in days},
        has_data_by_day={d: any(s.day == d for s in slots) for d in days},
        fetched_at=slots_repo.oldest_fetch(conn, offer.key, center_id, days),
        stale=core_slots.needs_refresh(conn, offer, center_id, days, now),
        prev_week=days[0] - timedelta(days=core_slots.WEEK_DAYS) if days[0] > today else None,
        next_week=days[-1] + timedelta(days=1) if days[-1] < last else None,
        today=today,
        last_day=last,
    )


@router.post("/c/{center_id:int}/turnos/huecos")
def refresh_slots(
    request: Request,
    conn: HouseConn,
    profile: CurrentProfile,
    settings: SettingsDep,
    center_id: int,
    o: Annotated[str, Form()] = "",
    dia: Annotated[str, Form()] = "",
) -> Response:
    offer = _offer(conn, center_id, o)
    if offer is None:
        return redirect(f"/reservar/c/{center_id}")
    now = datetime.now(settings.zone)
    target = core_catalog.target(conn, center_id, offer)
    try:
        day = date.fromisoformat(dia) if dia else None
    except ValueError:
        day = None
    try:
        core_slots.refresh_slots(conn, settings, profile.id, target, core_slots.week_of(now.date(), day), now)
    except portal.PortalError as exc:
        flash(request, f"No se pudieron consultar los turnos: {exc}")
    # Si la página lo pidió sola con fetch(), le basta con saber que ha terminado
    if _is_fetch(request):
        return Response(status_code=204)
    return redirect(slots_url(center_id, offer, dia))


def _planned_slots(conn, profile_id: int, center_id: int, offer: Offer, settings) -> set[tuple[date, time, str]]:
    """Turnos de esta oferta que el perfil ya tiene programados (activos)."""
    planned = set()
    for job in jobs_repo.list_jobs(conn, profile_id):
        if job.is_active and job.center_id == center_id and job.offer == offer:
            start = job.slot_at.astimezone(settings.zone)
            planned.add((start.date(), start.time().replace(tzinfo=None), job.activity))
    return planned


def slots_url(center_id: int, offer: Offer, day: str | date = "") -> str:
    params = {"o": offer.key} | ({"dia": str(day)} if day else {})
    return f"/reservar/c/{center_id}/turnos?{urlencode(params)}"


# --- reservar u observar el turno ----------------------------------------------------------

@router.get("/c/{center_id:int}/programar")
def confirm_form(
    request: Request,
    conn: HouseConn,
    profile: CurrentProfile,
    settings: SettingsDep,
    center_id: int,
    dia: Annotated[date, Query()],
    hora: Annotated[time, Query()],
    o: Annotated[str, Query()] = "",
    actividad: Annotated[str, Query()] = "",
) -> Response:
    center = centers_repo.get_center(conn, center_id)
    offer = _offer(conn, center_id, o)
    if center is None or offer is None:
        return redirect(f"/reservar/c/{center_id}")
    slot = _slot_view(conn, settings, offer, center_id, dia, hora, actividad)
    if slot is None:
        return redirect(slots_url(center_id, offer, dia))
    form = BookingForm(slot_date=dia.isoformat(), slot_time=f"{hora:%H:%M}", mode=mode_for(slot.status))
    existing = _existing_job(conn, settings, profile.id, center_id, offer, slot)
    weekly = _weekly(conn, profile.id, center_id, offer, slot)
    return _render_confirm(request, profile, center, offer, slot, form, existing=existing, weekly=weekly)


@router.post("/c/{center_id:int}/programar")
def confirm_submit(
    request: Request,
    conn: HouseConn,
    profile: CurrentProfile,
    settings: SettingsDep,
    center_id: int,
    slot_date: Annotated[str, Form()],
    slot_time: Annotated[str, Form()],
    mode: Annotated[str, Form()],
    o: Annotated[str, Form()] = "",
    activity: Annotated[str, Form()] = "",
    on_free: Annotated[str, Form()] = "reservar",
    fallback_watch: Annotated[bool, Form()] = False,
    repeat: Annotated[bool, Form()] = False,
) -> Response:
    center = centers_repo.get_center(conn, center_id)
    offer = _offer(conn, center_id, o)
    if center is None or offer is None:
        return redirect(f"/reservar/c/{center_id}")
    form = BookingForm(slot_date, slot_time, mode, on_free, fallback_watch, repeat)

    error = form.validate(settings.zone)
    slot_at = form.slot_at(settings.zone)
    slot = _slot_view(conn, settings, offer, center_id, slot_at.date(), slot_at.time(), activity) if slot_at else None
    if slot is None:
        flash(request, error or "Ese turno ya no aparece: elige otro.")
        return redirect(slots_url(center_id, offer))
    if error is None and form.mode != mode_for(slot.status):
        # Lo que se ofrece depende del estado del turno, que puede haber cambiado desde que se abrió la pantalla
        error = STATUS_CHANGED.get(slot.status, "Ese turno ya no se puede programar.")
        form.mode = mode_for(slot.status)
    if error:
        weekly = _weekly(conn, profile.id, center_id, offer, slot)
        return _render_confirm(request, profile, center, offer, slot, form, error, 400, weekly=weekly)
    if _existing_job(conn, settings, profile.id, center_id, offer, slot) is not None:
        flash(request, "Ya tenías ese turno programado: está en Mis reservas.")
        return redirect("/reservas")

    job_id = jobs_repo.create_job(
        conn,
        profile_id=profile.id,
        center_id=center.portal_id,
        center=center.name,
        activity=slot.activity,
        offer=offer,
        slot_at=slot_at,
        mode=form.mode,
        on_free=form.on_free,
        fallback_watch=form.fallback_watch,
    )
    job = jobs_repo.get_job(conn, job_id)
    if form.mode == "observar":
        message = "Vigilando el turno: te aviso por Telegram si se libera una plaza."
    elif slot.status == "sin_abrir":
        jobs_repo.set_status(conn, job_id, "esperando_apertura", core_booking.planned_message(settings, job))
        opens = slot.opens_at
        message = (f"Reserva planificada para el {core_booking.short_day(opens)} a las {opens:%H:%M}, cuando abra "
                   "el turno. Te aviso por Telegram con el resultado.")
    else:
        message = "Reservando ahora: en unos segundos verás aquí si se ha confirmado (y te llegará por Telegram)."
    if form.repeat:
        # En modo observar no hay casilla de vigilar: las semanas siguientes vigilan si no hay plaza
        rule = _start_weekly(conn, profile.id, center, offer, slot, form.fallback_watch or form.mode == "observar")
        jobs_repo.set_recurrence(conn, job_id, rule.id)
        message += f" Se repetirá {rule.label}: cada semana lo planifico para la apertura."
    conn.commit()
    worker = current_worker()
    if form.mode == "reservar" and slot.status != "sin_abrir" and worker is not None:
        worker.start_booking(job_id)  # ya está abierto: sin esperar a la siguiente vuelta del programador
    flash(request, message)
    return redirect("/reservas")


@router.post("/c/{center_id:int}/repetir")
def repeat_existing(
    request: Request,
    conn: HouseConn,
    profile: CurrentProfile,
    settings: SettingsDep,
    center_id: int,
    slot_date: Annotated[str, Form()],
    slot_time: Annotated[str, Form()],
    o: Annotated[str, Form()] = "",
    activity: Annotated[str, Form()] = "",
) -> Response:
    """Un turno que ya estaba programado (o reservado) pasa a repetirse cada semana."""
    center = centers_repo.get_center(conn, center_id)
    offer = _offer(conn, center_id, o)
    if center is None or offer is None:
        return redirect(f"/reservar/c/{center_id}")
    slot_at = BookingForm(slot_date, slot_time).slot_at(settings.zone)
    slot = _slot_view(conn, settings, offer, center_id, slot_at.date(), slot_at.time(), activity) if slot_at else None
    if slot is None:
        flash(request, "Ese turno ya no aparece: elige otro.")
        return redirect(slots_url(center_id, offer))
    rule = _start_weekly(conn, profile.id, center, offer, slot, fallback_watch=True)
    start = core_slots.slot_start(slot.day, slot.time, settings.zone)
    job = jobs_repo.find_taken_slot(conn, profile.id, center_id, offer, start, slot.activity)
    if job is not None and job.recurrence_id is None:
        jobs_repo.set_recurrence(conn, job.id, rule.id)
    conn.commit()
    flash(request, f"Se repetirá {rule.label}: cada semana lo planifico para la apertura.")
    return redirect("/reservas/calendario")


def _weekly(conn, profile_id: int, center_id: int, offer: Offer, slot) -> recurrences_repo.Recurrence | None:
    return recurrences_repo.find_active(conn, profile_id, center_id, offer, slot.activity, slot.day.weekday(), slot.time)


def _start_weekly(conn, profile_id: int, center, offer: Offer, slot, fallback_watch: bool) -> recurrences_repo.Recurrence:
    """La serie semanal de ese turno: la que ya hubiera activa o una nueva."""
    rule = _weekly(conn, profile_id, center.portal_id, offer, slot)
    if rule is None:
        rule_id = recurrences_repo.create(conn, profile_id, center.portal_id, center.name, slot.activity, offer,
                                          slot.day.weekday(), slot.time, fallback_watch)
        rule = recurrences_repo.get(conn, rule_id)
    return rule


# Qué se puede hacer con un turno según su estado: con plaza o sin abrir, reservar; completo, observar
def mode_for(status: str) -> str:
    return "observar" if status == "completo" else "reservar"


STATUS_CHANGED = {
    "completo": "El turno se ha llenado mientras tanto: ahora puedes observarlo por si se libera una plaza.",
    "libre": "Ahora hay plazas libres en este turno: ya puedes reservarlo.",
    "sin_abrir": "Este turno aún no ha abierto: planifica la reserva para la apertura.",
    "pasado": "Ese turno ya ha empezado.",
}


def _existing_job(conn, settings, profile_id: int, center_id: int, offer: Offer, slot) -> jobs_repo.Job | None:
    start = core_slots.slot_start(slot.day, slot.time, settings.zone)
    return jobs_repo.find_active_for_slot(conn, profile_id, center_id, offer, start, slot.activity)


def _slot_view(
    conn, settings, offer: Offer, center_id: int, day: date, at: time, activity: str
) -> core_slots.SlotView | None:
    stored = slots_repo.get_slot(conn, offer.key, center_id, day, at, activity)
    if stored is None:
        return None
    return core_slots.classify(stored, datetime.now(settings.zone), settings.zone)


def _render_confirm(
    request, profile, center, offer, slot, form: BookingForm, error: str | None = None, status_code=200,
    existing: jobs_repo.Job | None = None, weekly: recurrences_repo.Recurrence | None = None,
) -> Response:
    return render(
        request,
        "book.html",
        status_code,
        profile=profile,
        nav="reservar",
        center=center,
        offer=offer,
        slot=slot,
        back=slots_url(center.portal_id, offer, slot.day.isoformat()),
        error=error,
        values=form.values(),
        existing=existing,
        weekly=weekly,
        weekday_long=recurrences_repo.WEEKDAYS_LONG[slot.day.weekday()],
    )
