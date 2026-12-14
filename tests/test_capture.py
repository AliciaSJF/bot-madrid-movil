import pytest

from src.portal.capture import check_click


@pytest.mark.parametrize("text", ["Centros deportivos municipales", "La Fundi", "Entradas de uso libre",
                                  "Reserva de clases abiertas", "Pilates"])
def test_menus_can_be_clicked(text):
    check_click(text)


@pytest.mark.parametrize("text", ["19:00", "9:30", "Confirmar la compra", "Anular", "Reservar ahora", "Pagar"])
def test_hours_and_actions_are_never_clicked(text):
    with pytest.raises(ValueError):
        check_click(text)
