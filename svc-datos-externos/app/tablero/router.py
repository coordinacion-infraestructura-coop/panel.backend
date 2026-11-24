"""Tablero de Gobierno — reemplazo del Looker "Tablero - Min. de Gobierno"
(spec-tablero-gobierno-panel.md, ADR-028).

Todo el tablero es solo para `Admin` y `Autoridad` (decisión del usuario 2026-10-19), sin
chequeo de secretaría: es una vista transversal, como resumen_territorial. Cualquier otro rol
recibe 403.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.acciones_territorio import service as acciones_territorio
from app.acciones_territorio.schemas import AccionesLista, AnunciosLista, ResumenAccionesTerritorio
from app.auth import AuthUser, require_roles
from app.database import get_db
from app.tablero import actualizar, gestion, politico, service
from app.tablero.atp_historico import AtpHistoricoResponse
from app.tablero.fondo_federal import FondoFederalResponse
from app.tablero.schemas import (
    ComunidadesRegionalesResponse,
    ConveniosResponse,
    EleccionesResponse,
    FodemeepResponse,
    FondoAmbientalResponse,
    FocomResponse,
    FondoPermanenteResponse,
    FommepResponse,
    InicioResponse,
    IntendentesResponse,
    ObrasResponse,
    ReunionesResponse,
    ResumenResponse,
    TableroMetaResponse,
    TransferenciasResponse,
    VisitasGobernadorResponse,
    VisitasResponse,
)

ROLES_TABLERO = ("Admin", "Autoridad")

router = APIRouter(prefix="/tablero")


@router.get("/meta", response_model=TableroMetaResponse)
async def tablero_meta(
    db: AsyncSession = Depends(get_db),
    _user: AuthUser = Depends(require_roles(*ROLES_TABLERO)),
) -> TableroMetaResponse:
    """Filtros (localidades, años) y frescura de cada fuente, para la barra común del tablero."""
    return await service.get_meta(db)


_ANIO = Query(..., ge=2000, le=2100)
_CODIGOS = Query(None, description="Códigos INDEC del filtro territorial (vacío = toda la provincia)")


@router.get("/inicio", response_model=InicioResponse)
async def tablero_inicio(
    anio: int = _ANIO,
    codigo_indec: list[str] | None = _CODIGOS,
    db: AsyncSession = Depends(get_db),
    _user: AuthUser = Depends(require_roles(*ROLES_TABLERO)),
) -> InicioResponse:
    """KPIs de la portada y transferido por habitante por departamento (Etapa 1)."""
    return await service.get_inicio(db, anio, codigo_indec)


@router.get(
    "/transferencias/{seccion}",
    response_model=TransferenciasResponse | FodemeepResponse | FommepResponse | ResumenResponse
    | FondoPermanenteResponse | FondoAmbientalResponse | ComunidadesRegionalesResponse | FocomResponse
    | AtpHistoricoResponse | FondoFederalResponse,
)
async def tablero_transferencias(
    seccion: str,
    anio: int = _ANIO,
    codigo_indec: list[str] | None = _CODIGOS,
    db: AsyncSession = Depends(get_db),
    user: AuthUser = Depends(require_roles(*ROLES_TABLERO)),
):
    """`coparticipacion` y `fofindes`: serie mensual, acumulado y variación; desde la planilla de
    Gobierno cuando tiene el año (quincenas, neto, descuentos, retenciones, % a sueldos) y si no
    desde Transparencia. `fodemeep`, `fommep` y `resumen`: solo planillas (Etapa 2,
    spec-datos-externos-fase2-transferencias.md §5). `fondo-permanente`, `fondo-ambiental` y
    `comunidades-regionales`: planillas de fondos (Etapa 3, spec-datos-externos-fase3-fondos.md §4).
    `focom` y `atp-historico`: planilla "Gobierno" de la Privada (spec-datos-externos-privada-gobernador.md §7).
    `fondo-federal`: planilla "0. Fondo Federal" (spec-datos-externos-fase3b-fondo-federal.md §4); las
    observaciones solo van a `Admin` y `Autoridad`."""
    if seccion in service.SECCIONES_TRANSFERENCIAS:
        return await service.get_transferencias(db, seccion, anio, codigo_indec)
    if seccion in service.SECCIONES_PLANILLAS:
        return await service.get_seccion_planilla(db, seccion, anio, codigo_indec, user.role)
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "SECCION_INEXISTENTE", "message": f"Sección de transferencias desconocida: {seccion}"},
    )


@router.get(
    "/gestion/{seccion}",
    response_model=ObrasResponse | VisitasResponse | VisitasGobernadorResponse | ReunionesResponse | ConveniosResponse,
)
async def tablero_gestion(
    seccion: str,
    codigo_indec: list[str] | None = _CODIGOS,
    db: AsyncSession = Depends(get_db),
    _user: AuthUser = Depends(require_roles(*ROLES_TABLERO)),
):
    """Gestión territorial (Etapa 5, spec-datos-externos-fase5-gestion-territorial.md §4):
    `obras` (sin montos), `visitas`, `visitas-gobernador`, `reuniones` y `convenios`. Cada
    respuesta trae toda la gestión y cada año; la pantalla elige."""
    if seccion not in gestion.SECCIONES_GESTION:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "SECCION_INEXISTENTE", "message": f"Sección de gestión desconocida: {seccion}"},
        )
    return await gestion.get_seccion(db, seccion, codigo_indec)


@router.get("/politico/{seccion}", response_model=IntendentesResponse | EleccionesResponse)
async def tablero_politico(
    seccion: str,
    codigo_indec: list[str] | None = _CODIGOS,
    db: AsyncSession = Depends(get_db),
    _user: AuthUser = Depends(require_roles(*ROLES_TABLERO)),
):
    """Político (Etapa 6, spec-datos-externos-fase6-politico.md §4), solo `Admin` y `Autoridad`:
    `intendentes` (padrón con contacto) y `elecciones` (recalculadas desde los circuitos, con las
    diferencias contra las pestañas pegadas de la planilla)."""
    if seccion not in politico.SECCIONES_POLITICO:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "SECCION_INEXISTENTE", "message": f"Sección política desconocida: {seccion}"},
        )
    return await politico.get_seccion(db, seccion, codigo_indec)


SECCIONES_ACCIONES_TERRITORIO = ("resumen", "acciones", "anuncios")


@router.get(
    "/acciones-territorio/{seccion}",
    response_model=ResumenAccionesTerritorio | AccionesLista | AnunciosLista,
)
async def tablero_acciones_territorio(
    seccion: str,
    codigo_indec: list[str] | None = _CODIGOS,
    departamento: list[str] | None = Query(None, description="Departamentos (incluye acciones departamentales)"),
    anio: int | None = Query(None, ge=2000, le=2100),
    ministerio: str | None = None,
    eje: str | None = None,
    estado: str | None = None,
    relacion: str | None = Query(None, description="nuevo | complementa | revisar (solo `acciones`)"),
    q: str | None = Query(None, max_length=100),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    _user: AuthUser = Depends(require_roles(*ROLES_TABLERO)),
):
    """Acciones en Territorio (spec-datos-externos-acciones-territorio.md §7, ADR-037): `resumen`
    (KPIs, por estado, eje, ministerio y año, montos por moneda), `acciones` y `anuncios`
    (paginados, con detalle completo). Nunca devuelve lo que ya tenemos de otra fuente."""
    if seccion == "resumen":
        return await acciones_territorio.resumen(db, codigo_indec, departamento, anio)
    if seccion == "acciones":
        return await acciones_territorio.listar_acciones(
            db, codigo_indec, departamento, anio, ministerio, eje, estado, relacion, q, limit, offset
        )
    if seccion == "anuncios":
        return await acciones_territorio.listar_anuncios(
            db, codigo_indec, departamento, anio, ministerio, eje, estado, limit, offset
        )
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "SECCION_INEXISTENTE", "message": f"Sección desconocida: {seccion}"},
    )


@router.post("/actualizar")
async def tablero_actualizar(
    db: AsyncSession = Depends(get_db),
    user: AuthUser = Depends(require_roles(*ROLES_TABLERO)),
):
    """Dispara ya los jobs que traen las fuentes del tablero (spec-tablero-gobierno-actualizar.md).
    409 si hubo otro pedido en los últimos 15 minutos."""
    try:
        return await actualizar.disparar(db, user)
    except actualizar.ActualizacionReciente as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "ACTUALIZACION_RECIENTE", "message": "Ya se pidió una actualización hace menos de 15 minutos.",
                    "anterior": exc.anterior.isoformat()},
        )
    except actualizar.ActualizacionDeshabilitada as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={"code": "ACTUALIZACION_DESHABILITADA", "message": str(exc)})
