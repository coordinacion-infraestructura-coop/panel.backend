"""Lecturas del Tablero para Acciones en Territorio (spec §7, §8).

Reglas de §5.2: lo que ya tenemos (`ya_lo_tenemos`) nunca se muestra ni se suma; lo que está
en `revisar` se cuenta aparte y no suma; los montos se agregan por moneda, nunca juntos.

Filtro territorial: `codigo_indec` (localidades) y/o `departamento` (incluye las acciones
departamentales y las de parajes sin vincular de ese departamento). Sin filtro = provincia.
"""
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.acciones_territorio.models import ExtAtAccion, ExtAtAnuncio, ExtAtAnuncioTerritorio, ExtAtSyncLog
from app.acciones_territorio.normalizar import departamento_clave
from app.acciones_territorio.schemas import (
    AccionesLista,
    AccionFila,
    AnuncioFila,
    AnunciosLista,
    Conteo,
    ConteoMontos,
    MontoMoneda,
    ResumenAcciones,
    ResumenAccionesTerritorio,
    ResumenAnuncios,
)
from app.gob_privada.models import ExtGobAnuncio

VISIBLES = ("nuevo", "complementa")
RELACIONES_LISTA = ("nuevo", "complementa", "revisar")


def _deps(departamentos: list[str] | None) -> list[str]:
    return [d for d in (departamento_clave(x) for x in departamentos or []) if d]


def _territorio_acciones(stmt: Select, codigos: list[str] | None, departamentos: list[str] | None) -> Select:
    conds = []
    if codigos:
        conds.append(ExtAtAccion.codigo_indec.in_(codigos))
    if _deps(departamentos):
        conds.append(ExtAtAccion.departamento.in_(_deps(departamentos)))
    return stmt.where(or_(*conds)) if conds else stmt


def _base_acciones(stmt: Select, codigos, departamentos, anio: int | None, relaciones=VISIBLES) -> Select:
    stmt = stmt.where(ExtAtAccion.deleted_at.is_(None), ExtAtAccion.relacion.in_(relaciones))
    if anio:
        stmt = stmt.where(ExtAtAccion.anio == anio)
    return _territorio_acciones(stmt, codigos, departamentos)


async def _montos(db: AsyncSession, stmt_where) -> list[MontoMoneda]:
    rows = (await db.execute(stmt_where)).all()
    return [MontoMoneda(moneda=m, monto=float(s or 0), cantidad_con_monto=c) for m, s, c in rows]


async def _agrupado_con_montos(db: AsyncSession, col, codigos, departamentos, anio) -> list[ConteoMontos]:
    cantidades = (await db.execute(
        _base_acciones(select(col, func.count()), codigos, departamentos, anio).group_by(col)
    )).all()
    montos = (await db.execute(
        _base_acciones(
            select(col, ExtAtAccion.moneda, func.sum(ExtAtAccion.monto), func.count(ExtAtAccion.monto)),
            codigos, departamentos, anio,
        ).where(ExtAtAccion.monto.is_not(None)).group_by(col, ExtAtAccion.moneda)
    )).all()
    por_clave: dict = {}
    for clave, moneda, s, c in montos:
        por_clave.setdefault(clave, []).append(MontoMoneda(moneda=moneda, monto=float(s or 0), cantidad_con_monto=c))
    salida = [ConteoMontos(clave=k, cantidad=n, montos=por_clave.get(k, [])) for k, n in cantidades]
    return sorted(salida, key=lambda x: -x.cantidad)


async def _conteo(db: AsyncSession, stmt) -> list[Conteo]:
    filas = (await db.execute(stmt)).all()
    return sorted([Conteo(clave=None if k is None else str(k), cantidad=n) for k, n in filas], key=lambda x: -x.cantidad)


# ── Anuncios ─────────────────────────────────────────────────────────────────


async def _ids_anuncios_en_territorio(db: AsyncSession, codigos, departamentos) -> set[int] | None:
    """None = sin filtro territorial."""
    deps = _deps(departamentos)
    if not codigos and not deps:
        return None
    conds = []
    if codigos:
        conds.append(ExtAtAnuncioTerritorio.codigo_indec.in_(codigos))
    if deps:
        conds.append(ExtAtAnuncioTerritorio.departamento.in_(deps))
    ids = set((await db.execute(select(ExtAtAnuncioTerritorio.id_origen).where(or_(*conds)))).scalars().all())
    # Los de Gobierno ya traen su localidad en nuestra planilla.
    for ascasu, indec, dep in (await db.execute(
        select(ExtGobAnuncio.ascasu, ExtGobAnuncio.codigo_indec, ExtGobAnuncio.departamento)
    )).all():
        if (indec and codigos and indec in codigos) or (dep and deps and departamento_clave(dep) in deps):
            ids.add(ascasu)
    return ids


def _base_anuncios(stmt: Select, ids: set[int] | None, anio: int | None) -> Select:
    stmt = stmt.where(ExtAtAnuncio.deleted_at.is_(None))
    if ids is not None:
        stmt = stmt.where(ExtAtAnuncio.id_origen.in_(ids or {-1}))
    if anio:
        stmt = stmt.where(ExtAtAnuncio.anio == anio)
    return stmt


# ── Endpoints ────────────────────────────────────────────────────────────────


async def resumen(db: AsyncSession, codigos, departamentos, anio) -> ResumenAccionesTerritorio:
    cantidad = (await db.execute(_base_acciones(select(func.count()), codigos, departamentos, anio))).scalar_one()
    a_revisar = (await db.execute(
        _base_acciones(select(func.count()), codigos, departamentos, anio, relaciones=("revisar",))
    )).scalar_one()
    montos = await _montos(db, _base_acciones(
        select(ExtAtAccion.moneda, func.sum(ExtAtAccion.monto), func.count(ExtAtAccion.monto)),
        codigos, departamentos, anio,
    ).where(ExtAtAccion.monto.is_not(None)).group_by(ExtAtAccion.moneda))
    acciones = ResumenAcciones(
        cantidad=cantidad,
        a_revisar=a_revisar,
        montos=montos,
        por_estado=await _conteo(db, _base_acciones(
            select(ExtAtAccion.estado, func.count()), codigos, departamentos, anio).group_by(ExtAtAccion.estado)),
        por_eje=await _agrupado_con_montos(db, ExtAtAccion.eje, codigos, departamentos, anio),
        por_ministerio=await _agrupado_con_montos(db, ExtAtAccion.ministerio, codigos, departamentos, anio),
        por_anio=await _conteo(db, _base_acciones(
            select(ExtAtAccion.anio, func.count()), codigos, departamentos, None).group_by(ExtAtAccion.anio)),
    )
    ids = await _ids_anuncios_en_territorio(db, codigos, departamentos)
    anuncios = ResumenAnuncios(
        cantidad=(await db.execute(_base_anuncios(select(func.count()), ids, anio))).scalar_one(),
        por_estado=await _conteo(db, _base_anuncios(select(ExtAtAnuncio.estado, func.count()), ids, anio)
                                 .group_by(ExtAtAnuncio.estado)),
        por_eje=await _conteo(db, _base_anuncios(select(ExtAtAnuncio.eje, func.count()), ids, anio)
                              .group_by(ExtAtAnuncio.eje)),
        por_ministerio=await _conteo(db, _base_anuncios(select(ExtAtAnuncio.ministerio, func.count()), ids, anio)
                                     .group_by(ExtAtAnuncio.ministerio)),
    )
    actualizado = (await db.execute(
        select(func.max(ExtAtSyncLog.terminado_en)).where(ExtAtSyncLog.modo == "diario",
                                                          ExtAtSyncLog.estado.in_(("ok", "parcial")))
    )).scalar_one()
    return ResumenAccionesTerritorio(acciones=acciones, anuncios=anuncios, actualizado=actualizado)


async def listar_acciones(
    db: AsyncSession, codigos, departamentos, anio, ministerio, eje, estado, relacion, q, limit, offset
) -> AccionesLista:
    relaciones = (relacion,) if relacion in RELACIONES_LISTA else RELACIONES_LISTA
    stmt = _base_acciones(select(ExtAtAccion), codigos, departamentos, anio, relaciones=relaciones)
    if ministerio:
        stmt = stmt.where(ExtAtAccion.ministerio == ministerio)
    if eje:
        stmt = stmt.where(ExtAtAccion.eje == eje)
    if estado:
        stmt = stmt.where(ExtAtAccion.estado == estado)
    if q:
        patron = f"%{q.strip()}%"
        stmt = stmt.where(or_(ExtAtAccion.accion.ilike(patron), ExtAtAccion.detalle.ilike(patron),
                              ExtAtAccion.localidad_origen.ilike(patron)))
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    filas = (await db.execute(
        stmt.order_by(ExtAtAccion.fecha.desc().nulls_last(), ExtAtAccion.id).limit(limit).offset(offset)
    )).scalars().all()
    return AccionesLista(total=total, items=[
        AccionFila(
            id=a.id, fecha=a.fecha, anio=a.anio, departamento=a.departamento, localidad=a.localidad_origen,
            nivel_territorial=a.nivel_territorial, codigo_indec=a.codigo_indec, ministerio=a.ministerio,
            tipo=a.tipo, accion=a.accion, detalle=a.detalle, comentarios=a.comentarios, estado=a.estado,
            monto=float(a.monto) if a.monto is not None else None, moneda=a.moneda,
            avance=float(a.avance) if a.avance is not None else None, relacion=a.relacion, eje=a.eje,
        )
        for a in filas
    ])


async def listar_anuncios(
    db: AsyncSession, codigos, departamentos, anio, ministerio, eje, estado, limit, offset
) -> AnunciosLista:
    ids = await _ids_anuncios_en_territorio(db, codigos, departamentos)
    stmt = _base_anuncios(select(ExtAtAnuncio), ids, anio)
    if ministerio:
        stmt = stmt.where(ExtAtAnuncio.ministerio == ministerio)
    if eje:
        stmt = stmt.where(ExtAtAnuncio.eje == eje)
    if estado:
        stmt = stmt.where(ExtAtAnuncio.estado == estado)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    filas = (await db.execute(
        stmt.order_by(ExtAtAnuncio.fecha.desc().nulls_last(), ExtAtAnuncio.id_origen).limit(limit).offset(offset)
    )).scalars().all()
    # Los de Gobierno: el estado detallado y la fuente salen de nuestra planilla (manda la fuente propia).
    gob = {
        a.ascasu: a for a in (await db.execute(
            select(ExtGobAnuncio).where(ExtGobAnuncio.ascasu.in_([f.id_origen for f in filas if f.relacion == "ya_lo_tenemos"] or [-1]))
        )).scalars().all()
    }
    items = []
    for f in filas:
        g = gob.get(f.id_origen)
        fuentes = [u for u in (f.fuentes_anuncio or []) if isinstance(u, str)]
        if g and g.fuente_url and g.fuente_url not in fuentes:
            fuentes.insert(0, g.fuente_url)
        items.append(AnuncioFila(
            id_origen=f.id_origen, fecha=(g.fecha_anuncio if g and g.fecha_anuncio else f.fecha), anio=f.anio,
            ministerio=f.ministerio, anuncio=(g.anuncio if g and g.anuncio else f.anuncio),
            detalle=(g.detalle if g and g.detalle else f.detalle), estado=f.estado,
            estado_desagregado=(g.estado if g and g.estado else f.estado_desagregado),
            eje=f.eje, alcance=f.alcance, ambito=f.ambito, fuentes=fuentes,
            fuente="gobierno" if g else "acciones_territorio",
        ))
    return AnunciosLista(items=items, total=total)
