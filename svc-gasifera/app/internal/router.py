"""Endpoints internos, no expuestos por API Gateway.

Estos paths NO se declaran en infra/gateway/openapi.yaml a propósito — quedan
invisibles para el Gateway. El único control de acceso, cuando esto se
despliegue de verdad, es IAM a nivel de Cloud Run (--no-allow-unauthenticated):
solo principals con `roles/run.invoker` sobre el servicio pueden invocarlos.
No usan `Depends(get_current_user)` porque no hay JWT de Firebase en este flujo
(Cloud Scheduler -> OIDC -> Cloud Run IAM), y svc-gasifera en esta fase (solo
sync) no tiene ningún endpoint de negocio ni integración con portal_usuarios.

Ver spec: docs/files/spec-sync-gasifera-pit.md
"""
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.gas_pit import rollup as gas_pit_rollup
from app.gas_pit import sync as gas_pit_sync
from app.gas_pit.schemas import SyncResultResponse, SyncStatusResponse

router = APIRouter(prefix="/internal", tags=["internal"])


@router.post("/sync/gasifera-pit", response_model=SyncResultResponse)
async def sync_gasifera_pit(
    triggered_by: str = "cloud-scheduler",
    db: AsyncSession = Depends(get_db),
):
    try:
        return await gas_pit_sync.sync_from_sheet(db, triggered_by=triggered_by)
    except gas_pit_sync.SheetReadError as exc:
        # 502: la falla es de la fuente externa (Sheet/Sheets API), no del servicio.
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "SHEET_SYNC_FALLIDO", "message": str(exc)},
        )


@router.get("/sync/gasifera-pit/estado", response_model=SyncStatusResponse | None)
async def estado_sync_gasifera_pit(db: AsyncSession = Depends(get_db)):
    return await gas_pit_sync.get_last_sync_status(db)


@router.get("/gasifera/rollup-territorial")
async def rollup_territorial(db: AsyncSession = Depends(get_db)):
    """Consumido por resumen_territorial de svc-vivienda (ADR-017, mismo patrón
    que ADR-016 usó para svc-privada). Sólo la SA de svc-vivienda tiene
    roles/run.invoker sobre este servicio para este flujo."""
    return await gas_pit_rollup.rollup_territorial(db)


@router.get("/gasifera/acciones-territorio")
async def acciones_para_cruce(
    limit: int = Query(500, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """Acciones de gas para el cruce de Acciones en Territorio en svc-datos-externos
    (ADR-037). IAM-only: `svc-datos-externos@` con roles/run.invoker."""
    return await gas_pit_rollup.listar_acciones_para_cruce(db, limit=limit, offset=offset)
