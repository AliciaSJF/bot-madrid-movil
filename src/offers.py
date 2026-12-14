"""Qué se reserva: una «oferta» de un centro, tal como la ordena el portal.

En la página de un centro (`/DeportesWeb/Centro`) el portal agrupa las tarjetas por secciones
(«Reserva de clases abiertas», «Entradas de uso libre»…). Una sección trae categorías («Actividades en
sala») que al pulsarlas muestran actividades («Pilates»), o tarjetas que llevan directas a los turnos
(«Sala multitrabajo»). Una oferta es la ruta de títulos que hay que pulsar desde el centro:

    Offer("uso_libre", "", "Sala multitrabajo")
    Offer("clases", "Actividades en sala", "Pilates")

Se guarda en la BD como texto (`Offer.key`): "clases|Actividades en sala|Pilates".
Módulo sin dependencias: lo usan el portal, la BD y la web.
"""

from dataclasses import dataclass

# Secciones de la página del centro que sabemos reservar (títulos exactos del portal, verificados 2026-12-14)
SECTIONS = {
    "clases": "Reserva de clases abiertas",
    "uso_libre": "Entradas de uso libre",
}
SECTION_LABELS = {"clases": "Clases abiertas", "uso_libre": "Uso libre"}

SEPARATOR = "|"

# Jobs anteriores al flujo por centro: guardaban el servicio de la Home
LEGACY_SERVICES = {
    "multitrabajo": "uso_libre||Sala multitrabajo",
    # SIN VERIFICAR: título de la tarjeta en la página de un centro con piscina (en la Home es este)
    "piscina": "uso_libre||Nado libre en piscina cubierta",
}


@dataclass(frozen=True)
class Offer:
    section: str  # clave de SECTIONS
    category: str  # "" si la tarjeta cuelga directamente de la sección
    card: str  # título de la tarjeta que abre los turnos

    def __post_init__(self):
        if self.section not in SECTIONS:
            raise ValueError(f"Sección desconocida: {self.section!r}")
        if not self.card.strip():
            raise ValueError("La oferta necesita el título de la tarjeta")
        if SEPARATOR in self.category or SEPARATOR in self.card:
            raise ValueError("Título con un separador no admitido")

    @property
    def key(self) -> str:
        return SEPARATOR.join((self.section, self.category, self.card))

    @property
    def title(self) -> str:
        return self.card

    @property
    def path(self) -> tuple[str, ...]:
        """Títulos que hay que pulsar dentro de la sección, en orden."""
        return (self.category, self.card) if self.category else (self.card,)

    @classmethod
    def parse(cls, key: str) -> "Offer":
        """Lanza ValueError si la clave no es válida."""
        parts = (key or "").split(SEPARATOR)
        if len(parts) != 3:
            raise ValueError(f"Oferta no válida: {key!r}")
        return cls(*parts)


@dataclass(frozen=True)
class Target:
    """Lo que hay que abrir en el portal para ver los turnos: centro + oferta."""

    center_id: int  # facility_code del portal
    center_name: str  # título de la tarjeta del centro en la Home (se pulsa por nombre)
    offer: Offer
