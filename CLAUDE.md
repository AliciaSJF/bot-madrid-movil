# Bot de reservas – Deportes Madrid

Reserva entradas de uso libre y clases abiertas de polideportivos municipales de Madrid vía el portal web (`https://deportesweb.madrid.es/DeportesWeb/Login`), sin la app Madrid Móvil. Uso doméstico (2 personas). Web FastAPI + Jinja (PWA) + Telegram, en Docker. Si algo de aquí choca con el repo o el portal, para y pregunta.

**Fork:** la autora original lo corre en su Raspberry Pi con sus cuentas y su bot de Telegram; este fork corre en el homelab con cuentas y bot propios (solo chocarían si compartieran token de Telegram o cuenta del portal). Interés principal: centro «La Fundi» → sala de musculación, Pilates, Baloncesto acondicionamiento.

## Despliegue (homelab)

- Stack: `/srv/docker/stacks/bot-madrid-movil/` (`docker-compose.yml` + `.env` con el token de Telegram). Datos: `/srv/docker/volumes/bot-madrid-movil/`. Construir: `docker compose up -d --build`.
- Puerto solo en `127.0.0.1:8487`; acceso por Tailscale: `sudo tailscale serve --bg --https=8443 http://127.0.0.1:8487` (HTTPS, necesario para la PWA; el `:443` es de otra app). No exponer a internet.
- `data/` del repo es de root: para la CLI usar `DATA_DIR=/srv/docker/volumes/bot-madrid-movil`. El `.env` del repo no lleva token de Telegram (no tener dos copias escuchando el mismo bot).

## Reglas

- Nunca hacer una reserva real sin petición explícita en ese momento (en la app, pulsar «Reservar ahora» / «Planificar reserva» lo es). Al probar, usar los tests con el portal simulado.
- Nunca commitear secretos ni datos personales: `.env`, `state*.json`, `*.har`, `*.db`, `data/`, capturas. Fixtures saneados (contraseñas, cookies, tokens, ViewState, correos, nombres).
- Antes de programar un paso del portal no verificado, pedir captura/datos; no inventar selectores ni endpoints.
- No saltar captchas, verificaciones ni límites. Tras login fallido, no reintentar en bucle: parar y avisar.
- Sin dependencias pesadas. Commits y comentarios en español; código en inglés. Tests para la lógica propia; el portal se mockea (`tests/conftest.py` apaga la precarga y hace fallar `open_context`).
- Tras verificar algo del portal o cambiar algo relevante, actualizar este archivo.

## Diseño: móvil primero

- Diseñar y probar a ~375 px; una columna, nav abajo, toques ≥ 44 px, controles nativos (`date`, `time`, `select`). Sin frameworks JS pesados (HTMX solo cuando haga falta refresco parcial).
- Tarjetas, no tablas anchas. Una sola tarjeta para todo: `.tcard` (franja de color `tone-ok|danger|warn|muted|accent`; `.is-link` = toda la tarjeta pulsable). Separadores `.section-sep` / `.cat-title`.
- Turno completo → «Observar» como botón principal. Alertas importantes por Telegram.
- Estáticos con `?v=<hash>` (`static_url()`), si no el móvil usa CSS viejo.
- Antes de dar por buena una pantalla: capturas a 375 px en claro y oscuro con datos inventados y el portal bloqueado.

## Funcionamiento

- **Cuenta de casa** (contraseña común, scrypt, cookie firmada 60 días; se crea en `/configurar`) → **perfiles** estilo Netflix. Cada perfil: credenciales del portal cifradas (Fernet, clave en env), sesión Playwright (`data/sessions/<id>.json`), chat de Telegram, `pay_with_wallet`, centro principal, atajos.
- **Reservar** (`/reservar`): centro principal con atajos arriba, «Clases abiertas» y «Uso libre» → semana de turnos (bloques de 7 días desde hoy; flechas y selector de fecha hasta `MAX_WEEKS_AHEAD` = 8 semanas) → confirmar. La acción la decide el estado del turno: libre → «Reservar ahora», sin abrir → «Planificar reserva», completo → «Observar» (reservar sola / solo avisar). El servidor lo recomprueba y no deja programar dos veces el mismo turno.
- **Oferta** (`src/offers.py`): texto `"sección|categoría|tarjeta"` (p. ej. `clases|Actividades en sala|Pilates`) en `jobs.offer`, `slots.offer`, `catalog.offer`. `Target(centro, nombre, oferta)` es lo que abre `open_target`.
- **Modos:** `reservar` (en la apertura; con `fallback_watch` crea sola una vigilancia si no consigue plaza, salvo si el turno ya es suyo o error de navegador/portal) y `observar` (vigila hasta hora límite; `on_free` = `reservar` | `avisar`). Vigilancias no consultan el portal antes de la apertura. Intervalo mínimo 30 s, máximo de vigilancias activas bajo, consultas deduplicadas.
- Telegram: un bot para la casa; vincular chat con código de un solo uso (15 min, `/start` leído por `getUpdates`, sin webhook). Sin plaza → [👀 Observar] [Ignorar]; vigilancia `avisar` → [Reservar ahora]. `notify()` nunca lanza ni lleva datos sensibles.
- Editar perfil: contraseña vacía = no cambia; cambiar email/contraseña → estado «Sin probar» (si cambia email se borra la sesión); bloqueado con una reserva en marcha (`profile_lock`).
- **Precarga** (`src/core/prefetch.py`): al elegir perfil, probar conexión o abrir Reservar; solo con conexión `ok`. Nada de precarga ni vigilancias ±2 min alrededor de una apertura.
- **Reserva semanal** (`recurrences`, `src/core/recurring.py`): casilla «Repetir cada <día> a las <hora>» al reservar (o botón si el turno ya estaba programado). El programador, cada minuto, crea un job normal `reservar` (con `jobs.recurrence_id`) para cada semana que empieza en ≤ 7 días y aún no ha abierto; nunca para un turno ya abierto. Antes de la apertura, si el turno no aparece ese día → `fallido` sin pulsar y aviso (festivo/cambio de horario). Cancelar un job = saltar esa semana (no se recrea); «Dejar de repetir» no toca lo ya planificado.
- **Calendario** (`/reservas/calendario`): mes con jobs (sin cancelados/anulados) y semanas futuras de las series aún sin job («Se planificará», «Saltar esta semana»), y la lista de series.
- Anular desde la app: solo uso libre.
- `dry_run` eliminado: la columna queda para historial; jobs de prueba antiguos se cancelan.

## Portal (verificado salvo indicación)

**Técnica:** ASP.NET WebForms + UpdatePanels (postbacks con `__VIEWSTATE` etc.). Selectores en `src/portal/selectors.py`. Si el portal cambia, solo se toca `src/portal/`. El `token` de las URLs cambia en cada navegación: no guardarlo, llegar pulsando.

**Login:** siempre 200. Éxito = `pageRedirect` a `/DeportesWeb/Home`; fallo = «Intento de inicio de sesión no válido». El bot marca «No cerrar sesión», no acepta cookies. Si se llena `uLoginVerification` → verificación pedida, parar. Sesión caducada = aparece enlace `IniciarSesion` en Home. Sin sesión no hay uso libre ni clases.

**Navegación:** Home → centro (`/Centro?token=…`) → categoría (sustituye lista por UpdatePanel; `.cronos-nav-btn .cronos-btn` = volver) → actividad → `AltaEventos?token=…` con el centro ya elegido.
- Centros: se leen del script de la Home (`{ facility_code: '2', facility_name: 'La Fundi' }`, 71 centros) y se pulsan por nombre. `facility_code` igual en todos los servicios.
- Tarjetas del centro: el script las enlaza con `menu_code`/`menu_title` y `SelectSubmenu` (categoría) o `SelectMenu` (otra página). Se ignoran «Oferta de …» y secciones que no sean clases abiertas ni uso libre. «Escuelas y clases de inscripción mensual» = otro flujo, sin estudiar.
- Favoritos del portal son de la cuenta; la app los lee, nunca los escribe.

**Turnos (`AltaEventos`):** calendario `td[data-day='dd/mm/aaaa']` (datetimepicker con `minDate` hoy y `maxDate` hoy + 1 año; días de otro mes = avanzar con `th.next`); por actividad un `div.media` (`h4` nombre; primer `<p>` = edad «De N a M años» / «A partir de…» o calle de piscina; duración) y `ul.media-list › li.media` (`h4` hora, spans libres y `/aforo`, `<strike>` = no elegible). Cambiar de día: esperar a que la lista anterior se desconecte. Turno = día + hora + actividad (p. ej. «Nado libre · Calle central»). Estados: libre, completo, sin_abrir, pasado.
- **Apertura = inicio − 49 h** (uso libre y clases). Días sin abrir salen con libres = aforo.

**Carrito y pago:** pulsar la hora mete el turno en el carrito → `CarritoConfirmar`. Leer la página en ese momento da «Execution context was destroyed» = navegando, no error.
- Pagar **solo con Monedero** (radio `…payment_method_filter`, ninguno marcado por defecto). Sin monedero o saldo < total → error y aviso. Nunca tarjeta ni Bizum; si al confirmar sale del dominio → parar.
- Con **abono**: 0 formas de pago → confirmar directo. `pay_with_wallet` apagado = solo abono (si pide pago, no confirma y avisa).
- Confirmar solo si el carrito tiene **un** elemento, es este turno y no pide condiciones; si no, captura `carrito_no_valido`.
- Éxito: `CarritoResultado` + «Operación N» (monedero) o «Confirmado» + «Carrito N» (abono). Otra cosa tras confirmar = `revisar`, nunca `fallido`.
- Nunca pulsar «Eliminar el carrito»: caduca solo. Contador en `#spnCarrito`; el bot lo mira antes y tras cada clic. Si un aviso menciona «carrito», abrirlo desde `#aCarrito` (la URL a mano no vale): si es este turno lo paga, si no avisa y sigue. Carrito caducado → `CarritoResultado` «✖ Expirado» y se descarta: tratar como «caducado» y volver a pulsar.
- Turno pendiente en carrito → «La sesión seleccionada no permite más de 1 reserva(s) por persona.»: definitivo, retomar el carrito. «No se permiten más de 1 reservas por persona para cada día» parece contar lo pendiente en carrito (sin aclarar).

**Estrategia en la apertura** (`src/core/booking.py`, `src/worker/scheduler.py`):
- Preparar 60 s antes (sesión + centro + día abiertos). Medir desfase con la cabecera `Date` del portal (observado +0,9 s) y pulsar cuando el portal ya marca T, nunca antes.
- En la apertura el portal tarda 20–30 s por clic y se cae minutos: clic con `no_wait_after`, no repulsar mientras `get_isInAsyncPostBack()` (≤ 45 s), recarga solo cada 3 fallos, si la página se rompe reentrar con espera 2/4/8/15 s. Ventana `BOOKING_WINDOW_S` (10 min). Para antes solo con carrito, 0 plazas o mensaje definitivo. Captura de cada intento fallido en `data/capturas/reservas/job<id>/`.
- Una reserva a la vez **por perfil** (comparten carrito y sesión); anular espera igual. Dos instancias del bot con la misma cuenta: solo una encendida.

**Mis reservas / anular:** `/DeportesWeb/Account` → «Entradas de uso libre» → `Reservas?token=…` (tabla paginada de 10; estados vacío/Pendiente/Anulado/Asistido). `button[title='Consultar']` (pulsar por JS) → `…btnRefundCart` «Anular» → `…uWarningModal_btnYes` (`:visible`, id duplicado). El importe vuelve al monedero al momento. Movimientos monedero: hora en UTC.

**Rendimiento:** 3–10 s por página (timeout 45 s). No se descargan imágenes/fuentes; un solo navegador por proceso (`_BROWSER_LOCK`), se abre solo cuando hace falta. ~10 s por centro con la semana entera.

**Reglas de negocio:** máx. 2 sesiones/día (3 con Abono Deporte Madrid). Centros de gestión indirecta tienen abonos solo válidos en su centro. Nunca bucles de reservar/anular.

**Sin verificar:**
- Reserva real de una clase: si llega al mismo `CarritoConfirmar`, precio, si el abono la cubre; dónde aparecen las clases en *Mi cuenta*.
- Título de «Nado libre en piscina cubierta» en la página de un centro (migración de jobs antiguos).
- Plazos de anulación (24 h / 2 h / 10 min: información contradictoria). El bot aún no anula solo.
- Cuándo se activa la verificación de login. Si las 49 h son de reloj real o de pared (cambio de hora).
- Horas alternativas (`alt_times`): sin hacer.
- Si el portal ya lista los turnos de semanas lejanas (2–8 semanas): el calendario deja elegirlas, pero no se ha visto la lista.
- Que antes de la apertura la lista de `AltaEventos` muestre siempre los turnos del día (base de la comprobación de la reserva semanal; observado que los días sin abrir salen con libres = aforo).

## Convenciones técnicas

- Python 3.12+, Playwright (Chromium), FastAPI + Jinja, SQLite con `sqlite3` (sin ORM), `pydantic-settings` (`src/config.py`).
- `src/` es el paquete raíz (`from src.portal import ...`); scripts como módulo desde la raíz (`python -m scripts.cli`).
- `src/api/`: routers solo leen formulario, llaman a `forms` / `db` y renderizan; validación en `forms.py`, datos en `src/db/`. Pantalla nueva = router nuevo en `app.py`.
- BD versionada con `PRAGMA user_version` (`src/db/database.py`). Instantes en UTC; todo lo visible en `Europe/Madrid`.
- Sin contraseñas, cookies ni tokens en logs.

## Comandos

```bash
pip install -e ".[dev]" && python -m playwright install chromium
python -m scripts.cli web [--host 0.0.0.0 --reload]   # http://127.0.0.1:8000
python -m scripts.cli login --perfil <nombre>         # un intento, sin bucles
python -m scripts.cli capturar --perfil <nombre> [/DeportesWeb/Home ...]
pytest
```
