"""URLs y selectores del portal. Si el portal cambia, se toca aquí.

Cada selector indica si está verificado y cuándo. No añadir selectores inventados:
pedir captura o HTML del paso del portal antes.
"""

import re

BASE_URL = "https://deportesweb.madrid.es"
LOGIN_URL = f"{BASE_URL}/DeportesWeb/Login"
HOME_URL = f"{BASE_URL}/DeportesWeb/Home"
HOME_PATH = "/DeportesWeb/Home"
LOGIN_PATH = "/DeportesWeb/Login"

# --- Login: verificado el 2026-09-30 en la página pública (sin enviar el formulario) ---

# La página muestra tarjetas: "Correo y contraseña", "Sede electrónica", "No identificado".
# El formulario aparece al pulsar la primera.
LOGIN_OPTION_EMAIL = "article.navigation-section-widget-collection-item:has-text('Correo y contraseña')"
USERNAME_INPUT = "#ContentFixedSection_uLogin_txtIdentificador"
PASSWORD_INPUT = "#ContentFixedSection_uLogin_txtContrasena"
KEEP_SESSION_CHECKBOX = "#ContentFixedSection_uLogin_chkNoCerrarSesion"
LOGIN_BUTTON = "#ContentFixedSection_uLogin_btnLogin"

# Paneles de verificación: existen vacíos en la página; si se llenan, el portal pide algo más
LOGIN_VERIFICATION_PANELS = [
    "#ContentFixedSection_uLogin_uLoginVerification_uplContenedor",
    "#ContentFixedSection_uLoginVerification_uplContenedor",
]

# Del contexto del proyecto (respuesta del POST de login); pendiente de ver en pantalla
LOGIN_ERROR_TEXT = "Intento de inicio de sesión no válido"

# --- Estado de la sesión ---

# Verificado 2026-09-30: en Home como invitada hay un enlace con este postback.
# SIN VERIFICAR: que no aparezca con la sesión iniciada.
GUEST_LOGIN_LINK = "a[href*='IniciarSesion']"

# --- Bloqueos que el bot no debe intentar saltar ---

CAPTCHA = "iframe[src*='recaptcha'], iframe[src*='hcaptcha'], [id*='captcha' i], [class*='captcha' i]"

# --- Home con sesión: verificado 2026-09-30 ---

# Tarjetas de menú: article con h4[title]; navegan por JavaScript (sin href)
MENU_CARD = "article.navigation-section-widget-collection-item"

# Menús que contienen palabras de acción («Reserva…») pero solo navegan: el capturador puede pulsarlos
# (src/portal/capture.py). Títulos exactos, tal como salen en la tarjeta.
MENU_TITLES = frozenset({
    "Reserva de clases abiertas",  # verificado 2026-12-14 (sección de la Home y de cada centro)
})

# --- Navegación por centro: verificado 2026-12-14 con capturas (solo navegando) ---

# Cada sección de la Home o de un centro es section.navigation-section con su h2 de título
SECTION = "section.navigation-section"
SECTION_TITLE = "h2.navigation-section-title"
HOME_CENTERS_SECTION_TITLE = "Centros deportivos municipales"
# Las tarjetas de centro de la Home no llevan id en el HTML, pero el script de la página las enlaza así:
#   $collectionItemDiv.on('click', { facility_code: '2', facility_name: 'La Fundi' }, …SelectFacility)
# facility_code es el mismo número que en la lista de centros de un servicio (CENTER_CARD_BY_ID)
HOME_FACILITY_BINDING = re.compile(
    r"\{\s*facility_code:\s*'(\d+)',\s*facility_name:\s*'((?:[^'\\]|\\.)*)'\s*\}"
)
# Pulsar un centro lleva a /DeportesWeb/Centro?token=… (el token cambia: llegar siempre pulsando)
CENTER_PAGE_PATH = "/DeportesWeb/Centro"
CENTER_SECTIONS = "#ContentFixedSection_uCentro_uSecciones_divSections"
# En la página del centro, el script enlaza cada tarjeta con su menú:
#   .on('click', { menu_code: '8514', menu_title: 'Actividades en sala' }, …_doPostBackSelectSubmenu)
#   .on('click', { menu_code: '8503', menu_title: 'Sala multitrabajo', menu_type: 9 }, …_doPostBackSelectMenu)
# SelectSubmenu = categoría (al pulsarla, CENTER_SECTIONS pasa a listar sus actividades, misma URL);
# SelectMenu = lleva a otra página (los turnos, en las secciones que nos interesan)
CENTER_MENU_BINDING = re.compile(
    r"menu_code:\s*'(\d+)',\s*menu_title:\s*'((?:[^'\\]|\\.)*)'(?:,\s*menu_type:\s*(\d+))?\s*\},\s*"
    r"\w+_doPostBackSelect(Submenu|Menu)\b"
)
# Dentro de una categoría: botón de volver y su título (el de la categoría) encima de las actividades.
# Verificado 2026-12-14 con el portal real: pulsar el botón vuelve a las secciones (si fallara, se entra de nuevo)
SUBMENU_TITLE = CENTER_SECTIONS + " .cronos-nav-btn-title"
SUBMENU_BACK = CENTER_SECTIONS + " .cronos-nav-btn .cronos-btn"
# Tarjetas globales («Oferta de actividades por día y centro», «Oferta de entradas por uso y centro»):
# no son de este centro, no se ofrecen
GLOBAL_CARD = re.compile(r"^Oferta de", re.IGNORECASE)
READ_CENTER_SECTIONS_JS = """
sections => sections.map(s => ({
  title: s.querySelector('h2.navigation-section-title')?.textContent.trim() || '',
  cards: [...s.querySelectorAll('article.navigation-section-widget-collection-item h4[title]')]
    .map(h => h.getAttribute('title').trim()),
}))
"""

# --- Lista de centros de un servicio (AltaEventos?token=...): verificado 2026-09-30 ---

# Sala multitrabajo: 43 centros; nado libre: 36. El mismo centro tiene el mismo id en ambas.
CENTERS_CONTAINER = "#ContentFixedSection_uAltaEventos_uCentrosSeleccionar_divCentros"
CENTER_CARD = f"{CENTERS_CONTAINER} article.navigation-section-widget-collection-item"
# Dentro de cada tarjeta: h4[title] = nombre; span#..._spnFavorite_<id> con texto
# "favorite" / "favorite_border"; div.navigation-section-widget-collection-item-description[title] = dirección.
# <id> es el facility_code que usa el portal (p. ej. al marcar favorito).
# Con la navegación por centro esta lista ya no sale (el centro viene elegido); se usa solo si aparece.

# --- Turnos de un centro (tras pulsar el centro en la lista): verificado 2026-09-30 ---

# Tarjeta de un centro por su facility_code (se pulsa el título, no el corazón)
CENTER_CARD_BY_ID = CENTER_CARD + ":has(span[id$='_spnFavorite_{portal_id}']) h4"
# Calendario visible (hay otro en una ventana modal de "Elegir disponibilidad"; ese no)
SLOTS_DATEPICKER = "#ContentFixedSection_uAltaEventos_uAltaEventosFechas_datetimepicker"
DATEPICKER_DAY = SLOTS_DATEPICKER + " td[data-day='{day}']"  # day = dd/mm/aaaa
DATEPICKER_ACTIVE_DAY = SLOTS_DATEPICKER + " td.active"
DATEPICKER_NEXT = SLOTS_DATEPICKER + " .datepicker-days th.next"
SLOT_LISTS = "ul.media-list"
# Cada actividad: div.panel-body con un div.media (h4.media-heading = nombre, p = subtítulo/edad,
# duración, descripción) seguido de su ul.media-list. Un centro puede tener varias actividades
# con el mismo nombre: en piscina, una por calle ("Nado libre" + "Calle central" / "Calle CON
# BORDILLO" / "Calle SIN BORDILLO"). En sala el primer <p> es la edad ("A partir de 18 años"); en las
# clases y en la sala de algunos centros, "De 16 a 64 años" (verificado 2026-12-14): también es edad.
# Cada turno es li.media con h4 = hora, <strike> si no se puede elegir, y dos span: plazas
# libres y "/aforo". Los turnos que aún no abren salen con libres = aforo.
EXTRACT_SLOTS_JS = """
lists => lists.map(ul => {
  const info = ul.previousElementSibling;
  const title = (info?.querySelector('.media-heading') || ul.parentElement.querySelector('.media-heading'))
    ?.textContent.trim() || '';
  const first = info?.querySelector('p')?.textContent.trim() || '';
  const subtitle = /^(a partir|de \\d+ a \\d+ años)/i.test(first) ? '' : first;
  return {
    activity: subtitle ? `${title} · ${subtitle}` : title,
    slots: [...ul.querySelectorAll('li.media')].map(li => {
      const spans = li.querySelectorAll('span');
      return {
        time: li.querySelector('h4')?.textContent.trim() || '',
        struck: !!li.querySelector('strike'),
        free: parseInt(spans[0]?.textContent || '', 10),
        total: parseInt((spans[1]?.textContent || '').replace('/', ''), 10),
      };
    }),
  };
})
"""

# --- Carrito y pago: verificado 2026-09-30 (sin pulsar "Confirmar la compra") ---

# Pulsar la hora de un turno elegible lo mete en el carrito y lleva aquí
CART_PATH = "/DeportesWeb/Modulos/VentaServicios/CarritoConfirmar"
# Página de resultado del carrito. Verificado 2026-10-02: tras confirmar dice «Confirmado»; y si se abre
# desde la cabecera un carrito caducado, el portal lleva aquí con «Expirado» y lo descarta (después
# ya se puede añadir otro turno)
CART_RESULT_PATH = "/DeportesWeb/Modulos/VentaServicios/CarritoResultado"
CART_EXPIRED_TEXT = "Expirado"
# Enlace al carrito en la cabecera (verificado 2026-09-30): pulsarlo sí funciona, abrir la URL a mano no
HEADER_CART_LINK = "#aCarrito"
# Número de elementos en el carrito (<span id="spnCarrito" class="badge">1</span>; sin elementos no
# aparece). Verificado 2026-09-30: un turno pendiente que caducó seguía contando como 1.
CART_BADGE = "#spnCarrito"
# Cualquier aviso que hable del carrito (p. ej. «La operación no se puede realizar porque el carrito
# ya está expirado.», verificado 2026-09-30) significa que hay que ir a mirar el carrito
CART_ALERT = re.compile(r"carrito", re.IGNORECASE)
# Mensaje al pulsar un turno que ya está en tu carrito o ya reservaste (verificado 2026-09-30):
# «La sesión seleccionada no permite más de 1 reserva(s) por persona.»
ALREADY_BOOKED_TEXT = "no permite más de"
# Con el abono (02/10): «No se permiten más de 1 reservas por persona para cada día.» Salió mientras
# había un turno pendiente en el carrito y dejó de salir al caducar este: se trata como aviso del carrito
DAILY_LIMIT_TEXT = "reservas por persona para cada día"
# Abrir el carrito por URL no sirve: el portal devuelve a Home ("el estado de la página ha variado")
CART_ITEMS = "ul.list-group.cart > li.list-group-item:not([id$='_liTotal'])"
CART_TOTAL = "[id$='uCarritoConfirmar_liTotal']"
PAYMENT_METHODS = "#ContentFixedSection_uCarritoConfirmar_divPaymentMethods li.list-group-item"
PAYMENT_WALLET_TEXT = "Monedero"  # el orden en pantalla es Tarjeta bancaria, Bizum, Monedero; ninguno marcado
CART_TERMS = "#ContentFixedSection_uCarritoConfirmar_divTerms"  # vacío al verlo; si trae casillas, no seguir
CART_CONFIRM_BUTTON = "#ContentFixedSection_uCarritoConfirmar_btnConfirmCart"
PORTAL_HOST = "deportesweb.madrid.es"
# Avisos de los UpdatePanel (p. ej. uCentrosSeleccionar_uAlert_showDanger)
VISIBLE_ALERTS = "[id*='uAlert']:visible, .alert:visible"

# --- Mis reservas y anulación: verificado 2026-09-30 con una anulación real ---

ACCOUNT_LINK = "a[href*='MiCuenta']"  # el correo de la cabecera (postback «MiCuenta»)
ACCOUNT_PATH = "/DeportesWeb/Account"
ACCOUNT_CARD = "article:has(h4[title='{title}'])"
ACCOUNT_FREE_USE_CARD = "Entradas de uso libre"
ACCOUNT_WALLET_CARD = "Movimientos monedero"
# Tabla de reservas (10 por página). Columnas visibles: estado («Pendiente», «Anulado», «Asistido»
# o vacío), fecha dd/mm/aaaa, día, hora inicio, hora fin, asistencia, actividad, sala, centro, apellidos,
# nombre, importe. El centro puede venir sin tildes («Juan de Dios Roman»).
RESERVATION_ROWS = "table tbody tr"
RESERVATION_CONSULT = "button[title='Consultar']"  # clase hidden-lg: se pulsa por JS
# SIN VERIFICAR: la paginación («« ‹ 1 2 3 › »») se vio en el texto, no se ha pulsado
TABLE_NEXT_PAGE = "ul.pagination li:not(.disabled) a:text-is('›')"
CANCEL_BUTTON = "#ContentSection_uReservas_uCarritosFicha_btnRefundCart"  # «Anular» en la ficha
CANCEL_CONFIRM_YES = "#ContentSection_uReservas_uCarritosFicha_uWarningModal_btnYes:visible"  # hay dos con ese id
CANCELLED_TEXT = "Anulado"
WALLET_BALANCE = re.compile(r"Saldo actual\s+(\d{1,4}(?:\.\d{3})*,\d{2})\s*€")
