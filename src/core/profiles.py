"""Editar un perfil: nombre y color, y también su cuenta del portal."""

import sqlite3

from src import portal
from src.config import Settings
from src.core.booking import profile_lock
from src.db import crypto
from src.db import profiles as profiles_repo


def edit_profile(
    conn: sqlite3.Connection,
    settings: Settings,
    profile_id: int,
    display_name: str,
    color: str,
    portal_username: str,
    new_password: str = "",
) -> str | None:
    """Guarda los cambios (ya validados). Devuelve un mensaje de error o None.

    Contraseña vacía = se queda la que había. Si cambia el email, la sesión guardada era de
    la otra cuenta y se borra. Con una reserva del perfil en marcha no se tocan las
    credenciales: ese navegador está usando la sesión.
    """
    current = profiles_repo.get_profile(conn, profile_id)
    if current is None:
        return "Ese perfil no existe."
    email_changed = portal_username != current.portal_username
    credentials_changed = email_changed or bool(new_password)

    try:
        password_enc = crypto.encrypt(settings, new_password) if new_password else None
    except crypto.MissingKeyError:
        return "Falta FERNET_KEY en el servidor: no se puede guardar la contraseña."

    lock = profile_lock(profile_id)
    if credentials_changed and not lock.acquire(blocking=False):
        return "El bot está haciendo una reserva de este perfil: cambia el email o la contraseña en unos minutos."
    try:
        profiles_repo.update_profile(conn, profile_id, display_name, color, portal_username, password_enc)
        conn.commit()
        if email_changed:
            portal.forget_session(settings, profile_id)
    finally:
        if credentials_changed:
            lock.release()
    return None
