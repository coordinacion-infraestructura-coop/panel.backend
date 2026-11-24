"""Resuelve (departamento, localidad) contra el padrón oficial de svc-vivienda
en sync-time (ADR-024, docs/files/spec-normalizacion-localidades.md §4.5).

svc-datos-externos no mantiene su propia tabla de alias/correspondencias
(spec-resumen-territorial-tablero-v2.md §2.4) — llama a este endpoint una vez
por corrida con todas las filas del batch, mismo patrón que ya usan
svc-gasifera/svc-gralgob (mismo módulo, adaptado).

Llamada HTTP saliente best-effort — nunca lanza; si falla, el sync persiste
las filas sin `id_geo`/`match_tipo` resueltos en vez de abortar.
"""
import logging

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


def _mint_id_token(audience: str) -> str | None:
    try:
        from google.auth.transport.requests import Request as GoogleRequest
        from google.oauth2 import id_token

        return id_token.fetch_id_token(GoogleRequest(), audience)
    except Exception as exc:  # noqa: BLE001 — sin credenciales (local/test) es esperable
        logger.warning("geo_resolver: no se pudo mintear ID token: %s", exc)
        return None


async def resolver_localidades(
    items: list[tuple[str | None, str | None]],
    cantidades: list[int] | None = None,
) -> list[tuple[str | None, str | None]]:
    """Devuelve `[(id_geo, match_tipo), ...]` alineado con `items`. Ante
    cualquier fallo (red, servicio caído, timeout) devuelve todo `(None,
    None)` — el sync sigue su curso sin bloquear (mismo criterio tolerante
    que gasífera/gralgob).

    `cantidades` (alineado con `items`) es cuántas filas tiene cada par: los
    pares llegan deduplicados y svc-vivienda lo muestra en la pantalla de
    localidades sin resolver (spec-geo-asignacion-manual-localidades.md §3.3)."""
    vacio: list[tuple[str | None, str | None]] = [(None, None)] * len(items)
    if not items or not settings.resolver_localidades_enabled or not settings.svc_vivienda_internal_url:
        return vacio

    base = settings.svc_vivienda_internal_url.rstrip("/")
    url = f"{base}/internal/geo/resolver-localidades"
    cantidades = cantidades or [None] * len(items)
    payload = {
        "items": [
            {"departamento": dep, "localidad": loc, "cantidad": cantidad}
            for (dep, loc), cantidad in zip(items, cantidades)
        ],
        "origen": "datos_externos",
    }
    try:
        token = _mint_id_token(base)
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code != 200:
            logger.warning("geo_resolver: %s respondió %s", url, resp.status_code)
            return vacio
        resultados = resp.json()["resultados"]
        return [(r["id_geo"], r["match_tipo"]) for r in resultados]
    except Exception as exc:  # noqa: BLE001 — tolerante por diseño, nunca rompe el sync
        logger.warning("geo_resolver: fallo resolviendo localidades (%s): %r", url, exc)
        return vacio


async def resolver_localidades_estricto(
    items: list[tuple[str | None, str | None]],
    origen: str,
    registrar_pendientes: bool = True,
) -> list[tuple[str | None, str | None]] | None:
    """Igual que `resolver_localidades`, pero devuelve `None` si la llamada falla, para que
    el que llama pueda distinguir "sin resolver" de "svc-vivienda no respondió". Lo usa
    Acciones en Territorio, que clasifica por localidad y no puede seguir a ciegas
    (spec-datos-externos-acciones-territorio.md §4.4). Si el resolver está apagado (local,
    tests) devuelve todo sin resolver, como la otra función."""
    if not items:
        return []
    if not settings.resolver_localidades_enabled or not settings.svc_vivienda_internal_url:
        return [(None, None)] * len(items)
    base = settings.svc_vivienda_internal_url.rstrip("/")
    url = f"{base}/internal/geo/resolver-localidades"
    payload = {
        "items": [{"departamento": dep, "localidad": loc} for dep, loc in items],
        "origen": origen,
        "registrar_pendientes": registrar_pendientes,
    }
    try:
        token = _mint_id_token(base)
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code != 200:
            logger.warning("geo_resolver: %s respondió %s", url, resp.status_code)
            return None
        resultados = resp.json()["resultados"]
        if len(resultados) != len(items):
            logger.warning("geo_resolver: %s devolvió %d resultados para %d items", url, len(resultados), len(items))
            return None
        return [(r["id_geo"], r["match_tipo"]) for r in resultados]
    except Exception as exc:  # noqa: BLE001
        logger.warning("geo_resolver: fallo resolviendo localidades (%s): %r", url, exc)
        return None
