"""Endpoints internos, no expuestos por API Gateway.

Estos paths NO se declaran en infra/gateway/openapi.yaml a propósito — quedan
invisibles para el Gateway. El único control de acceso es IAM a nivel de
Cloud Run (--no-allow-unauthenticated): solo principals con `roles/run.invoker`
sobre el servicio pueden invocarlos. No usan `Depends(get_current_user)` porque
no hay JWT de Firebase en este flujo (Cloud Scheduler → OIDC → Cloud Run IAM).

Ver spec: docs/files/spec-sync-cc-checklist-tecnico.md
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser
from app.config import settings
from app.cordon_cuneta import checklist_sync
from app.gobierno_abierto import export_vivienda
from app.cordon_cuneta.checklist_schemas import SyncResultResponse
from app.database import get_db
from app.geo import service as geo_service
from app.geo.schemas import ResolverRequest, ResolverResponse
from app.integrations import privada_sync
from app.internal import planificacion_lineas as planificacion_lineas_mod
from app.mi_lugar import valuacion_idecor
from app.notificaciones import service as notificaciones_service
from app.notificaciones.schemas import NotificacionIn
from app.portal.repository import get_portal_user
from app.resumen_territorial import service as resumen_service

router = APIRouter(prefix="/internal", tags=["internal"])

# Actor sintético para las corridas disparadas por Cloud Scheduler (no hay JWT en este flujo)
_SCHEDULER_ACTOR = AuthUser(uid="cloud-scheduler", email="cloud-scheduler", role="system", secretarias=[])


@router.post("/sync/cordon-cuneta-checklist", response_model=SyncResultResponse)
async def sync_cordon_cuneta_checklist(
    triggered_by: str = "cloud-scheduler",
    db: AsyncSession = Depends(get_db),
):
    try:
        return await checklist_sync.sync_from_sheet(db, triggered_by=triggered_by)
    except checklist_sync.SheetReadError as exc:
        # 502: la falla es de la fuente externa (Sheet/Sheets API), no del servicio.
        # Cloud Scheduler marca esta ejecución como fallida — dispara la alerta
        # de Cloud Monitoring configurada sobre este endpoint.
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "SHEET_SYNC_FALLIDO", "message": str(exc)},
        )


@router.post("/gobierno-abierto/vivienda/sync")
async def sync_gobabierto_vivienda(
    triggered_by: str = "scheduler",
    db: AsyncSession = Depends(get_db),
):
    """Reescribe la pestaña "Vivienda" de la planilla de Gobierno Abierto con los pagos de
    hitos de CC/CH/ML (ADR-034, spec-export-gobierno-abierto-vivienda.md §4). Lo llama
    Cloud Scheduler cada hora; corrige lo que no se pudo escribir al guardar un hito."""
    if not settings.gobabierto_export_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "GOBABIERTO_EXPORT_DESHABILITADO", "message": "Exportación deshabilitada"},
        )
    origen = triggered_by if triggered_by in ("scheduler", "manual") else "scheduler"
    try:
        filas = await export_vivienda.sincronizar(db, origen=origen)
    except export_vivienda.GobAbiertoSyncError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "GOBABIERTO_SYNC_FALLIDO", "message": str(exc)},
        )
    return {"filas": filas}


@router.get("/portal/usuarios/{email}")
async def portal_usuario_por_email(email: str, db: AsyncSession = Depends(get_db)):
    """Lookup de rol + secretarías de un usuario del portal, para consumo cross-service
    (ADR-015). Lo llama `svc-privada` (SA con `roles/run.invoker` sobre este servicio) para
    resolver la auth sin conectarse a `db_vivienda`. Sólo usuarios activos — 404 si no existe
    o está inactivo (el caller degrada a rol `invitado`, igual que `app/auth.py`)."""
    usuario = await get_portal_user(db, email)
    if usuario is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "USUARIO_NO_REGISTRADO", "message": "Usuario no encontrado o inactivo"},
        )
    return {
        "email": usuario.email,
        "rol": usuario.rol,
        "nombre": usuario.nombre,
        "secretarias": [s.secretaria for s in usuario.secretarias],
        # Aditivo (spec-portal-areas-de-acceso.md §5): los servicios que no tienen áreas lo ignoran.
        "areas": [{"secretaria": a.secretaria, "area": a.area, "nivel": a.nivel} for a in usuario.areas],
        "activo": usuario.activo,
    }


@router.post("/notificaciones")
async def crear_notificacion_interna(
    payload: NotificacionIn, db: AsyncSession = Depends(get_db)
):
    """Alta de una notificación del feed interno. La invocan jobs (Cloud Scheduler) u
    otros servicios vía IAM — este path NO se declara en el API Gateway. El alta desde
    la UI todavía no existe (se define en un paso posterior)."""
    n = await notificaciones_service.crear(db, _SCHEDULER_ACTOR, payload.model_dump())
    return {"id": n.id}


@router.get("/geo/padron")
async def padron_localidades(db: AsyncSession = Depends(get_db)):
    """Padrón oficial de localidades completo, para los servicios que guardan
    un espejo de solo lectura (svc-privada — ADR-026,
    docs/files/spec-privada-padron-oficial.md §3.1)."""
    return await geo_service.listar_padron(db)


@router.post("/geo/resolver-localidades", response_model=ResolverResponse)
async def resolver_localidades(payload: ResolverRequest, db: AsyncSession = Depends(get_db)):
    """Resolución batch (departamento, localidad) → id_geo del padrón oficial,
    para consumo cross-service (ADR-024). Lo llaman `svc-gasifera`/`svc-gralgob`
    en sync-time con la SA correspondiente (`roles/run.invoker` ya otorgado por
    ADR-015/ADR-023). Ver docs/files/spec-normalizacion-localidades.md §4.3."""
    resultados = await geo_service.resolver_lote(
        db, [(item.departamento, item.localidad) for item in payload.items],
        origen=payload.origen,
        cantidades=[item.cantidad for item in payload.items],
        registrar_pendientes=payload.registrar_pendientes,
    )
    return {
        "resultados": [
            {
                "departamento_in": r.departamento_in,
                "localidad_in": r.localidad_in,
                "id_geo": r.id_geo,
                "departamento_oficial": r.departamento_oficial,
                "localidad_oficial": r.localidad_oficial,
                "match_tipo": r.match_tipo,
            }
            for r in resultados
        ]
    }


@router.post("/resumen-territorial/actualizar")
async def actualizar_resumen_territorial(db: AsyncSession = Depends(get_db)):
    """Recalcula el snapshot del Resumen Territorial. Lo dispara Cloud Scheduler
    (OIDC → Cloud Run IAM). El fetch de Privada es tolerante a fallos dentro del
    cómputo; un 502 acá significa que falló el cálculo de Vivienda o el guardado."""
    try:
        snapshot = await resumen_service.actualizar_resumen(db, _SCHEDULER_ACTOR)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "RESUMEN_TERRITORIAL_FALLIDO", "message": str(exc)},
        )
    return {
        "computed_at": snapshot.computed_at,
        "duracion_ms": snapshot.duracion_ms,
        "total_localidades": snapshot.payload.get("total_localidades"),
        "generado_para_areas": snapshot.payload.get("generado_para_areas"),
    }


@router.get("/planificacion/lineas")
async def planificacion_lineas(programa: str, db: AsyncSession = Depends(get_db)):
    """Filas vivas de CC/CH/ML por `id_geo`, de solo lectura, para la planificación de
    programas de svc-privada (ADR-036, spec-privada-planificacion-programas.md §6). Sólo la SA
    de svc-privada tiene `roles/run.invoker`. No escribe nada."""
    if programa not in planificacion_lineas_mod.PROGRAMAS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "PROGRAMA_DESCONOCIDO", "message": f"Programa '{programa}' no soportado"},
        )
    return await planificacion_lineas_mod.lineas(db, programa)


@router.post("/mi-lugar/valuacion-idecor/actualizar")
async def actualizar_valuacion_idecor_ml(db: AsyncSession = Depends(get_db)):
    """Cloud Scheduler semanal: recalcula el valor fiscal sugerido y el valor de
    referencia de mercado de todos los proyectos de Expropiación
    (spec-mi-lugar-valor-fiscal-idecor.md §5.4). Fail-open por proyecto; nunca
    modifica `valor_fiscal`."""
    if not valuacion_idecor.habilitada():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "VALUACION_IDECOR_DESHABILITADA", "message": "VALUACION_IDECOR_ENABLED está apagado"},
        )
    return await valuacion_idecor.recalcular_todos(db)


@router.post("/privada-sync/reintentar-pendientes")
async def reintentar_pendientes_privada(
    motivo: str | None = None, dry_run: bool = True, db: AsyncSession = Depends(get_db),
):
    """Re-sincroniza con svc-privada los casos de Vivienda en PENDING_REVIEW
    (spec-vinculacion-vivienda-privada.md v1.1.0 §5). `dry_run=true` por default:
    sólo lista. Pensado para correr a mano (cuenta con `run.invoker`), no Scheduler."""
    return await privada_sync.reintentar_pendientes(db, motivo=motivo, dry_run=dry_run)
