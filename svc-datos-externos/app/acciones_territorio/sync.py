"""Sincronización de Acciones en Territorio (spec-datos-externos-acciones-territorio.md §4).

Dos modos:
- `diario`: todas las acciones y anuncios + territorio de anuncios por departamento.
- `territorio_localidad` (semanal): territorio de anuncios localidad por localidad.

Orden de trabajo, pensado para no tener una conexión a la base abierta durante la descarga
(≈ 15 min, la instancia tiene pocas conexiones):
1. Se registra la corrida `en_curso` y se hace commit (corta cualquier corrida paralela).
2. Se descarga todo del sitio, sin tocar la base.
3. Se verifica la integridad (total y conteos por departamento contra lo que informa el
   sitio), se resuelven localidades y se vincula con lo nuestro.
4. Se escribe: altas, actualizaciones, bajas lógicas (solo si la corrida es completa y no
   cae más del 10 %), historial de estado y log.
"""
import logging
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.acciones_territorio import normalizar as nz
from app.acciones_territorio.normalizar import departamento_clave
from app.acciones_territorio.cliente import FILTROS_TODO, ClienteAccionesTerritorio, FuenteError
from app.acciones_territorio.ejes import AsignadorEje
from app.acciones_territorio.models import (
    ExtAtAccion,
    ExtAtAccionEstadoHist,
    ExtAtAnuncio,
    ExtAtAnuncioTerritorio,
    ExtAtEjeRegla,
    ExtAtSyncLog,
)
from app.acciones_territorio.vinculo import Referencias, Vinculador
from app.config import settings
from app.gob_fondos.models import ExtGobFpermPrestamo
from app.gob_gestion.models import ExtGobObra
from app.gob_privada.models import ExtGobAnuncio, ExtGobFocom
from app.gob_transferencias.models import _now
from app.gobierno.models import ExtGobLocalidad
from app.integrations import gasifera_acciones, geo_resolver

logger = logging.getLogger(__name__)

ORIGEN = "acciones_territorio"
MIN_PROPORCION = 0.9  # freno de bajas (spec §4.3)
LOTE = 500
CORRIDA_COLGADA = timedelta(minutes=90)


class SyncEnCurso(Exception):
    """Ya hay una corrida en curso."""


class SyncDeshabilitado(Exception):
    pass


# ── Helpers de escritura ──────────────────────────────────────────────────────


async def _aplicar(db: AsyncSession, stmt: Any, filas: list[dict], errores: list[str]) -> int:
    """Ejecuta `stmt` en lotes, cada uno en su SAVEPOINT. Si un lote falla, reintenta fila
    por fila para que una fila mala no arruine el resto (patrón de checklist_sync.py)."""
    hechas = 0
    for i in range(0, len(filas), LOTE):
        lote = filas[i : i + LOTE]
        try:
            async with db.begin_nested():
                await db.execute(stmt, lote)
            hechas += len(lote)
        except Exception:  # noqa: BLE001
            for f in lote:
                try:
                    async with db.begin_nested():
                        await db.execute(stmt, [f])
                    hechas += 1
                except Exception as exc:  # noqa: BLE001
                    errores.append(f"{type(exc).__name__}: {str(exc)[:200]}")
    return hechas


def _aware(dt: datetime) -> datetime:
    """SQLite devuelve fechas sin zona; Postgres con zona. Se comparan siempre en UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _dec(v: Any) -> Decimal | None:
    return None if v is None else Decimal(str(v))


# ── Lecturas de nuestras fuentes ─────────────────────────────────────────────


async def _referencias(db: AsyncSession) -> Referencias:
    ref = Referencias()
    for id_obra, indec, nombre in (await db.execute(
        select(ExtGobObra.id_obra, ExtGobObra.codigo_indec, ExtGobObra.nombre)
    )).all():
        if indec:
            ref.obras.setdefault(indec, []).append((id_obra, nz.texto_norm(nombre)))
    for id_focom, ocurrencia, indec, monto in (await db.execute(
        select(ExtGobFocom.id_focom, ExtGobFocom.ocurrencia, ExtGobFocom.codigo_indec, ExtGobFocom.monto)
    )).all():
        if indec:
            ref.focom.setdefault(indec, []).append((f"{id_focom}|{ocurrencia}", _dec(monto)))
    for indec, fecha, monto in (await db.execute(
        select(ExtGobFpermPrestamo.codigo_indec, ExtGobFpermPrestamo.fecha, ExtGobFpermPrestamo.monto_total)
    )).all():
        if indec:
            ref.prestamos.setdefault(indec, []).append((f"{indec}|{fecha}|{monto}", _dec(monto), fecha))
    ref.ascasu = set((await db.execute(select(ExtGobAnuncio.ascasu))).scalars().all())

    gas = await gasifera_acciones.leer_acciones_gas()
    if gas is None:
        ref.gas = None
    else:
        ref.gas = {}
        for g in gas:
            if g.get("id_geo"):
                ref.gas.setdefault(g["id_geo"], []).append((g["id"], nz.texto_norm(g.get("accion"))))
    return ref


async def _indec_por_id_geo(db: AsyncSession) -> dict[str, str]:
    rows = (await db.execute(select(ExtGobLocalidad.id_geo, ExtGobLocalidad.codigo_indec))).all()
    return {id_geo: indec for id_geo, indec in rows if id_geo}


async def _asignador_eje(db: AsyncSession) -> AsignadorEje:
    rows = (await db.execute(
        select(ExtAtEjeRegla.id, ExtAtEjeRegla.ministerio, ExtAtEjeRegla.tipo, ExtAtEjeRegla.eje)
    )).all()
    return AsignadorEje([tuple(r) for r in rows])


async def _resolver_geo(pares: list[tuple[str, str]]) -> dict[tuple[str, str], str | None]:
    """(departamento, localidad) → id_geo. Lanza FuenteError si svc-vivienda no responde."""
    res = await geo_resolver.resolver_localidades_estricto(pares, origen=ORIGEN, registrar_pendientes=False)
    if res is None:
        raise FuenteError("el resolvedor de localidades de svc-vivienda no respondió; no se tocó ningún dato")
    return {par: id_geo for par, (id_geo, _tipo) in zip(pares, res)}


# ── Corrida ──────────────────────────────────────────────────────────────────


async def _abrir_log(db: AsyncSession, modo: str, disparado_por: str | None) -> ExtAtSyncLog:
    ultima = (await db.execute(
        select(ExtAtSyncLog).where(ExtAtSyncLog.estado == "en_curso").order_by(ExtAtSyncLog.id.desc()).limit(1)
    )).scalar_one_or_none()
    if ultima is not None and _aware(ultima.iniciado_en) > _now() - CORRIDA_COLGADA:
        raise SyncEnCurso(f"hay una corrida en curso desde {ultima.iniciado_en.isoformat()}")
    log = ExtAtSyncLog(modo=modo, disparado_por=disparado_por, estado="en_curso")
    db.add(log)
    await db.commit()
    return log


async def _cerrar_log(db: AsyncSession, log: ExtAtSyncLog, estado: str, error: str | None = None) -> None:
    log.estado = estado
    log.error = error
    log.terminado_en = _now()
    await db.commit()


def _cliente(transport: Any = None, dormir: Any = None) -> ClienteAccionesTerritorio:
    kw: dict[str, Any] = {"pausa_segundos": settings.acciones_territorio_pausa_segundos}
    if transport is not None:
        kw["transport"] = transport
    if dormir is not None:
        kw["dormir"] = dormir
    return ClienteAccionesTerritorio(
        settings.acciones_territorio_base_url,
        settings.acciones_territorio_usuario,
        settings.acciones_territorio_password,
        **kw,
    )


async def sincronizar(
    db: AsyncSession, modo: str = "diario", disparado_por: str | None = None, *, transport: Any = None, dormir: Any = None
) -> ExtAtSyncLog:
    if not settings.acciones_territorio_sync_enabled:
        raise SyncDeshabilitado("ACCIONES_TERRITORIO_SYNC_ENABLED está apagado")
    if modo not in ("diario", "territorio_localidad"):
        raise ValueError(f"modo desconocido: {modo}")
    log = await _abrir_log(db, modo, disparado_por)
    cliente = _cliente(transport, dormir)
    try:
        async with cliente:
            if modo == "diario":
                await _corrida_diaria(db, cliente, log)
            else:
                await _corrida_territorio_localidad(db, cliente, log)
        log.pedidos, log.reintentos_429 = cliente.pedidos, cliente.reintentos_429
        await _cerrar_log(db, log, "parcial" if (log.resumen or {}).get("avisos") else "ok")
    except FuenteError as exc:
        await db.rollback()
        log.pedidos, log.reintentos_429 = cliente.pedidos, cliente.reintentos_429
        await _cerrar_log(db, log, "error", str(exc))
        raise
    except Exception as exc:
        await db.rollback()
        await _cerrar_log(db, log, "error", f"{type(exc).__name__}: {str(exc)[:500]}")
        raise
    return log


async def _corrida_diaria(db: AsyncSession, cliente: ClienteAccionesTerritorio, log: ExtAtSyncLog) -> None:
    avisos: list[str] = []

    # 2. Descarga (sin tocar la base)
    consulta = await cliente.acciones_consulta(FILTROS_TODO)
    filas, total, completa = await cliente.todas_las_paginas(lambda p: cliente.acciones_pagina(FILTROS_TODO, p))
    conteos_sitio = (consulta.get("mapa") or {}).get("conteos") or {}
    conteos_leidos = Counter(f.get("Departamento") for f in filas)
    if conteos_sitio and dict(conteos_leidos) != {k: v for k, v in conteos_sitio.items() if v}:
        completa = False
        avisos.append("los conteos por departamento no coinciden con los del sitio")
    if not completa:
        avisos.append(f"descarga incompleta de acciones: {len(filas)} de {total}")

    anuncios, total_anuncios, anuncios_completos = await cliente.todas_las_paginas(
        lambda p: cliente.anuncios_pagina({"departamentos": [], "localidades": []}, p)
    )
    if not anuncios_completos:
        avisos.append(f"descarga incompleta de anuncios: {len(anuncios)} de {total_anuncios}")

    opciones = await cliente.opciones()
    territorio_dep: list[tuple[int, str]] = []
    territorio_dep_completo = True
    for d in opciones.get("departamentos") or []:
        dep = d["valor"] if isinstance(d, dict) else d
        ids, _t, ok = await cliente.todas_las_paginas(
            lambda p, dep=dep: cliente.anuncios_pagina({"departamentos": [dep], "localidades": []}, p)
        )
        territorio_dep_completo &= ok
        territorio_dep += [(a["id"], dep) for a in ids if "id" in a]

    log.acciones_leidas, log.acciones_total_origen, log.anuncios_leidos = len(filas), total, len(anuncios)

    # 3. Localidades, referencias, ejes
    pares = sorted({
        (f.get("Departamento") or "", f.get("Localidad") or "")
        for f in filas if not nz.es_departamental(f.get("Localidad"))
    })
    geo = await _resolver_geo(pares)
    indec_de = await _indec_por_id_geo(db)
    ref = await _referencias(db)
    if ref.gas is None:
        avisos.append("no se pudieron leer las acciones de Gasífera: Cooperativas y Mutuales queda en 'revisar'")
    ejes = await _asignador_eje(db)
    vinculador = Vinculador(ref)

    # 4. Escritura
    stats = await _escribir_acciones(db, log, filas, completa, geo, indec_de, vinculador, ejes, avisos)
    stats_an = await _escribir_anuncios(db, anuncios, anuncios_completos, vinculador)
    if territorio_dep_completo:
        await _reemplazar_territorio(
            db, "departamento", [(i, dep, None, None, departamento_clave(dep)) for i, dep in territorio_dep]
        )
    else:
        avisos.append("territorio de anuncios por departamento incompleto: se conservó el anterior")
    log.resumen = {**stats, "anuncios": stats_an, "avisos": avisos}


async def _escribir_acciones(
    db: AsyncSession,
    log: ExtAtSyncLog,
    filas: list[dict],
    completa: bool,
    geo: dict[tuple[str, str], str | None],
    indec_de: dict[str, str],
    vinculador: Vinculador,
    ejes: AsignadorEje,
    avisos: list[str],
) -> dict:
    ahora = _now()
    existentes = {
        (a.clave_identidad, a.ocurrencia): a
        for a in (await db.execute(select(ExtAtAccion))).scalars().all()
    }
    activas_antes = sum(1 for a in existentes.values() if a.deleted_at is None)

    altas: list[dict] = []
    cambios: list[dict] = []
    tocar: list[dict] = []
    hist: list[dict] = []
    vistos: set[tuple[str, int]] = set()
    relaciones: Counter = Counter()
    sin_vincular = sin_eje = actualizadas = sin_cambios = reactivadas = 0

    for clave, ocurrencia, h, fila in sorted(nz.asignar_ocurrencias(filas), key=lambda x: (x[0], x[1])):
        vistos.add((clave, ocurrencia))
        cols = nz.fila_a_columnas(fila)
        if nz.es_departamental(fila.get("Localidad")):
            nivel, id_geo = "departamento", None
        else:
            id_geo = geo.get((fila.get("Departamento") or "", fila.get("Localidad") or ""))
            nivel = "localidad" if id_geo else "departamento"
            if not id_geo:
                sin_vincular += 1
        cols.update(
            nivel_territorial=nivel, id_geo=id_geo, codigo_indec=indec_de.get(id_geo) if id_geo else None,
            departamento=departamento_clave(cols["departamento_origen"]),
        )
        r = vinculador.vincular(cols)
        regla_id, eje = ejes.asignar(cols["ministerio"], cols["tipo"])
        if eje is None:
            sin_eje += 1
        cols.update(relacion=r.relacion, vinculo_tabla=r.vinculo_tabla, vinculo_clave=r.vinculo_clave,
                    eje=eje, eje_regla_id=regla_id)
        relaciones[r.relacion] += 1

        previa = existentes.get((clave, ocurrencia))
        if previa is None:
            altas.append({**cols, "clave_identidad": clave, "ocurrencia": ocurrencia, "hash_contenido": h,
                          "primera_vez": ahora, "ultima_vez": ahora, "created_at": ahora, "updated_at": ahora})
            continue
        if previa.deleted_at is not None:
            reactivadas += 1
        if previa.hash_contenido != h:
            actualizadas += 1
            if previa.estado != cols["estado"] or _dec(previa.avance) != _dec(cols["avance"]):
                hist.append({"accion_id": previa.id, "estado_anterior": previa.estado, "estado_nuevo": cols["estado"],
                             "avance_anterior": previa.avance, "avance_nuevo": cols["avance"],
                             "sync_log_id": log.id, "detectado_en": ahora})
        derivados_iguales = all(
            getattr(previa, k) == cols[k]
            for k in ("relacion", "vinculo_tabla", "vinculo_clave", "eje", "eje_regla_id", "id_geo", "codigo_indec", "nivel_territorial")
        )
        if previa.hash_contenido == h and derivados_iguales and previa.deleted_at is None:
            sin_cambios += 1
            tocar.append({"id": previa.id, "ultima_vez": ahora})
        else:
            cambios.append({**cols, "id": previa.id, "hash_contenido": h, "ultima_vez": ahora,
                            "updated_at": ahora, "deleted_at": None})

    errores: list[str] = []
    await _aplicar(db, insert(ExtAtAccion), altas, errores)
    await _aplicar(db, update(ExtAtAccion), cambios, errores)
    await _aplicar(db, update(ExtAtAccion), tocar, errores)
    await _aplicar(db, insert(ExtAtAccionEstadoHist), hist, errores)

    bajas = [a.id for k, a in existentes.items() if k not in vistos and a.deleted_at is None]
    dadas_de_baja = 0
    if bajas:
        if not completa:
            avisos.append(f"{len(bajas)} acciones no aparecieron, pero la corrida no es completa: no se dieron de baja")
        elif activas_antes and len(vistos) < activas_antes * MIN_PROPORCION:
            avisos.append(f"freno de bajas: se leyeron {len(vistos)} contra {activas_antes} activas")
        else:
            dadas_de_baja = await _aplicar(
                db, update(ExtAtAccion), [{"id": i, "deleted_at": ahora, "updated_at": ahora} for i in bajas], errores
            )
    if errores:
        avisos.append(f"{len(errores)} filas no se pudieron escribir; primera: {errores[0]}")

    log.nuevas, log.actualizadas, log.sin_cambios = len(altas), actualizadas, sin_cambios
    log.dadas_de_baja, log.reactivadas, log.sin_vincular, log.sin_eje = dadas_de_baja, reactivadas, sin_vincular, sin_eje
    return {"relaciones": dict(relaciones), "historial_estado": len(hist)}


async def _escribir_anuncios(db: AsyncSession, anuncios: list[dict], completa: bool, vinculador: Vinculador) -> dict:
    ahora = _now()
    existentes = {a.id_origen: a for a in (await db.execute(select(ExtAtAnuncio))).scalars().all()}
    altas, cambios, tocar, vistos = [], [], [], set()
    relaciones: Counter = Counter()
    for a in anuncios:
        if "id" not in a:
            continue
        id_origen = int(a["id"])
        if id_origen in vistos:
            continue
        vistos.add(id_origen)
        cols = nz.anuncio_a_columnas(a)
        h = nz.hash_anuncio(a)
        r = vinculador.vincular_anuncio(id_origen)
        relaciones[r.relacion] += 1
        cols.update(relacion=r.relacion, vinculo_tabla=r.vinculo_tabla, vinculo_clave=r.vinculo_clave)
        previa = existentes.get(id_origen)
        if previa is None:
            altas.append({**cols, "id_origen": id_origen, "hash_contenido": h, "primera_vez": ahora,
                          "ultima_vez": ahora, "created_at": ahora, "updated_at": ahora})
        elif previa.hash_contenido == h and previa.relacion == r.relacion and previa.deleted_at is None:
            tocar.append({"id": previa.id, "ultima_vez": ahora})
        else:
            cambios.append({**cols, "id": previa.id, "hash_contenido": h, "ultima_vez": ahora,
                            "updated_at": ahora, "deleted_at": None})
    errores: list[str] = []
    await _aplicar(db, insert(ExtAtAnuncio), altas, errores)
    await _aplicar(db, update(ExtAtAnuncio), cambios, errores)
    await _aplicar(db, update(ExtAtAnuncio), tocar, errores)
    bajas = 0
    if completa:
        ids = [a.id for k, a in existentes.items() if k not in vistos and a.deleted_at is None]
        if ids and len(vistos) >= len([a for a in existentes.values() if a.deleted_at is None]) * MIN_PROPORCION:
            bajas = await _aplicar(db, update(ExtAtAnuncio),
                                   [{"id": i, "deleted_at": ahora, "updated_at": ahora} for i in ids], errores)
    return {"nuevos": len(altas), "actualizados": len(cambios), "sin_cambios": len(tocar), "dados_de_baja": bajas,
            "relaciones": dict(relaciones), "errores": len(errores)}


async def _reemplazar_territorio(
    db: AsyncSession, nivel: str, filas: list[tuple[int, str, str | None, str | None, str | None]]
) -> None:
    """Reemplaza el territorio de un nivel: (id_origen, clave_territorio, id_geo, codigo_indec, departamento)."""
    ahora = _now()
    unicas = {(i, clave): (id_geo, indec, dep) for i, clave, id_geo, indec, dep in filas}
    async with db.begin_nested():
        await db.execute(delete(ExtAtAnuncioTerritorio).where(ExtAtAnuncioTerritorio.nivel_territorial == nivel))
        valores = [
            {"id_origen": i, "nivel_territorial": nivel, "clave_territorio": clave[:200], "id_geo": id_geo,
             "codigo_indec": indec, "departamento": dep, "created_at": ahora, "updated_at": ahora}
            for (i, clave), (id_geo, indec, dep) in unicas.items()
        ]
        for k in range(0, len(valores), LOTE):
            await db.execute(insert(ExtAtAnuncioTerritorio), valores[k : k + LOTE])


async def _corrida_territorio_localidad(db: AsyncSession, cliente: ClienteAccionesTerritorio, log: ExtAtSyncLog) -> None:
    """Pasada semanal: anuncios de cada localidad del sitio que resuelve al padrón (spec §4.5)."""
    avisos: list[str] = []
    opciones = await cliente.opciones()
    valores = [(x["valor"] if isinstance(x, dict) else x) for x in opciones.get("localidades") or []]
    pares = []
    for v in valores:
        loc, dep = nz.separar_localidad(v)
        if not nz.es_departamental(loc):
            pares.append((dep, loc, v))
    geo = await _resolver_geo([(dep, loc) for dep, loc, _ in pares])
    indec_de = await _indec_por_id_geo(db)

    filas: list[tuple[int, str, str | None, str | None, str | None]] = []
    completo = True
    consultadas = 0
    for dep, loc, valor in pares:
        id_geo = geo.get((dep, loc))
        if not id_geo:
            continue
        consultadas += 1
        anuncios, _t, ok = await cliente.todas_las_paginas(
            lambda p, valor=valor: cliente.anuncios_pagina({"departamentos": [], "localidades": [valor]}, p)
        )
        completo &= ok
        filas += [(a["id"], valor, id_geo, indec_de.get(id_geo), departamento_clave(dep)) for a in anuncios if "id" in a]
    if completo:
        await _reemplazar_territorio(db, "localidad", filas)
    else:
        avisos.append("pasada por localidad incompleta: se conservó el territorio anterior")
    log.resumen = {"localidades_consultadas": consultadas, "vinculos_territorio": len(filas), "avisos": avisos}


async def ultimo_estado(db: AsyncSession) -> list[ExtAtSyncLog]:
    """Última corrida de cada modo."""
    salida = []
    for modo in ("diario", "territorio_localidad"):
        log = (await db.execute(
            select(ExtAtSyncLog).where(ExtAtSyncLog.modo == modo).order_by(ExtAtSyncLog.id.desc()).limit(1)
        )).scalar_one_or_none()
        if log:
            salida.append(log)
    return salida
