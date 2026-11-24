"""Acciones de gas de svc-gasifera, para vincularlas con las de Acciones en Territorio y no
duplicarlas (ADR-037, spec-datos-externos-acciones-territorio.md §5.1).

IAM-only: `GET {SVC_GASIFERA_INTERNAL_URL}/internal/gasifera/acciones-territorio`, con
`svc-datos-externos@` como `run.invoker`. Devuelve `None` si está apagado o falla: el
vinculador deja esas filas en `revisar` (fail-closed, nunca las marca como nuevas).
"""
import logging

import httpx

from app.config import settings
from app.integrations.geo_resolver import _mint_id_token

logger = logging.getLogger(__name__)

_LIMITE = 1000


async def leer_acciones_gas() -> list[dict] | None:
    if not settings.gasifera_acciones_fetch_enabled or not settings.svc_gasifera_internal_url:
        return None
    base = settings.svc_gasifera_internal_url.rstrip("/")
    url = f"{base}/internal/gasifera/acciones-territorio"
    try:
        token = _mint_id_token(base)
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        items: list[dict] = []
        async with httpx.AsyncClient(timeout=60) as client:
            offset = 0
            while True:
                resp = await client.get(url, params={"limit": _LIMITE, "offset": offset}, headers=headers)
                if resp.status_code != 200:
                    logger.warning("gasifera_acciones: %s respondió %s", url, resp.status_code)
                    return None
                data = resp.json()
                items.extend(data["items"])
                offset += _LIMITE
                if offset >= data["total"] or not data["items"]:
                    return items
    except Exception as exc:  # noqa: BLE001
        logger.warning("gasifera_acciones: fallo leyendo %s: %r", url, exc)
        return None
