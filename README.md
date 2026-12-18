# bot-madrid-movil

Bot personal para reservar clases abiertas (Pilates, Baloncesto acondicionamiento…) y entradas de uso libre (sala multitrabajo, nado libre) en los centros deportivos municipales de Madrid a través de `deportesweb.madrid.es`. Corre con Docker (en una Raspberry Pi o en un servidor de casa) y se maneja desde una web pensada para el móvil.

Uso doméstico para dos personas. El contexto completo, las decisiones y el plan por hitos están en [CLAUDE.md](CLAUDE.md).

## Arranque rápido

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env             # y rellenar FERNET_KEY
pytest
python -m scripts.cli web      # abre http://127.0.0.1:8000
```
