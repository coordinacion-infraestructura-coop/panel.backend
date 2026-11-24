"""El endpoint interno de sync no requiere JWT de Firebase (se protege con IAM
de Cloud Run) — se prueba con AsyncClient sin overridear get_current_user."""
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.main import app

from tests.test_cc_checklist_sync import ROW_MATCH_POR_NOMBRE, _fixture_rows, _mock_sheet


@pytest.mark.asyncio
async def test_sync_endpoint_no_requiere_auth_firebase(db_session: AsyncSession):
    """No se overridea get_current_user — el endpoint /internal no depende de él."""
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with _mock_sheet(_fixture_rows(ROW_MATCH_POR_NOMBRE)):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                r = await c.post("/internal/sync/cordon-cuneta-checklist")
        assert r.status_code == 200
        data = r.json()
        assert data["filas_leidas"] == 1
        assert data["filas_insertadas"] == 1
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_sync_endpoint_default_triggered_by_scheduler(db_session: AsyncSession):
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with patch(
            "app.integrations.google_sheets.get_values", new=AsyncMock(return_value=[])
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                r = await c.post("/internal/sync/cordon-cuneta-checklist")
        assert r.status_code == 200
        assert r.json() == {
            "filas_leidas": 0,
            "filas_insertadas": 0,
            "filas_actualizadas": 0,
            "filas_error": 0,
            "errores": [],
        }
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_sync_endpoint_devuelve_502_si_falla_lectura_del_sheet(db_session: AsyncSession):
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with patch(
            "app.integrations.google_sheets.get_values",
            new=AsyncMock(side_effect=RuntimeError("Sheet no compartido con la SA")),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                r = await c.post("/internal/sync/cordon-cuneta-checklist")
        assert r.status_code == 502
        assert r.json()["detail"]["code"] == "SHEET_SYNC_FALLIDO"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_portal_usuario_lookup_interno(db_session: AsyncSession):
    """GET /internal/portal/usuarios/{email} — lo consume svc-privada (ADR-015)."""
    from app.portal.models import PortalUsuario, PortalUsuarioSecretaria

    db_session.add(PortalUsuario(email="priv@test.com", nombre="Priv", rol="Supervisor", activo=True))
    db_session.add(PortalUsuarioSecretaria(email="priv@test.com", secretaria="privada"))
    db_session.add(PortalUsuario(email="inactivo@test.com", nombre="X", rol="Operador", activo=False))
    await db_session.flush()

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            ok = await c.get("/internal/portal/usuarios/PRIV@test.com")  # case-insensitive
            faltante = await c.get("/internal/portal/usuarios/nadie@test.com")
            inactivo = await c.get("/internal/portal/usuarios/inactivo@test.com")
            wrong_prefix = await c.get("/api/v1/internal/portal/usuarios/priv@test.com")
        assert ok.status_code == 200
        assert ok.json() == {
            "email": "priv@test.com", "rol": "Supervisor", "nombre": "Priv",
            "secretarias": ["privada"], "areas": [], "activo": True,
        }
        assert faltante.status_code == 404
        assert inactivo.status_code == 404  # sólo usuarios activos
        assert wrong_prefix.status_code == 404  # nunca bajo /api/v1
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_sync_endpoint_no_esta_bajo_api_v1(db_session: AsyncSession):
    """El path no debe pasar por el prefijo /api/v1 — el Gateway nunca lo enruta a propósito."""
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with patch(
            "app.integrations.google_sheets.get_values", new=AsyncMock(return_value=[])
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                r_wrong_prefix = await c.post("/api/v1/internal/sync/cordon-cuneta-checklist")
                r_correct = await c.post("/internal/sync/cordon-cuneta-checklist")
        assert r_wrong_prefix.status_code == 404
        assert r_correct.status_code == 200
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_resolver_localidades_interno_batch(db_session: AsyncSession):
    """POST /internal/geo/resolver-localidades — lo consumen Gasífera/Gralgob en
    sync-time (ADR-024). No requiere JWT (IAM-only)."""
    from app.geo.models import GeoLocalidad

    db_session.add(GeoLocalidad(id_geo="443", departamento="Río Cuarto", localidad="Paso del Durazno", activo=True))
    await db_session.flush()

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            r = await c.post("/internal/geo/resolver-localidades", json={"items": [
                {"departamento": "Río Cuarto", "localidad": "Paso del Durazno"},
                {"departamento": "Capital", "localidad": "No Existe"},
            ]})
        assert r.status_code == 200
        resultados = r.json()["resultados"]
        assert resultados[0]["id_geo"] == "443"
        assert resultados[0]["match_tipo"] == "exacto"
        assert resultados[1]["id_geo"] is None
        assert resultados[1]["match_tipo"] == "sin_match"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_resolver_localidades_interno_sin_registrar_pendientes(db_session: AsyncSession):
    """`registrar_pendientes: false` resuelve igual pero no deja pendientes ni
    notificaciones (spec-datos-externos-acciones-territorio.md §4.4)."""
    from sqlalchemy import select
    from app.geo.models import GeoPendiente
    from app.notificaciones.models import Notificacion

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            r = await c.post("/internal/geo/resolver-localidades", json={
                "items": [{"departamento": "Capital", "localidad": "Paraje Inexistente"}],
                "origen": "acciones_territorio",
                "registrar_pendientes": False,
            })
        assert r.status_code == 200
        assert r.json()["resultados"][0]["match_tipo"] == "sin_match"
        assert (await db_session.execute(select(GeoPendiente))).scalars().all() == []
        assert (await db_session.execute(select(Notificacion))).scalars().all() == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_resolver_localidades_interno_propaga_origen_a_la_notificacion(db_session: AsyncSession):
    """El `origen` del payload (ej. "gas_pit") se propaga a la notificación de
    localidades sin resolver (ADR-024, 2026-09-29)."""
    from sqlalchemy import select
    from app.notificaciones.models import Notificacion

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            r = await c.post("/internal/geo/resolver-localidades", json={
                "items": [{"departamento": "Capital", "localidad": "No Existe"}],
                "origen": "gas_pit",
            })
        assert r.status_code == 200
        notifs = (await db_session.execute(select(Notificacion))).scalars().all()
        assert len(notifs) == 1
        assert "gas_pit" in notifs[0].titulo
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_padron_interno_devuelve_activas_e_inactivas(db_session: AsyncSession):
    """GET /internal/geo/padron — lo consume svc-privada para su espejo (ADR-026)."""
    from app.geo.models import GeoLocalidad

    db_session.add(GeoLocalidad(id_geo="141", departamento="PUNILLA", localidad="CHARBONIER", activo=True))
    db_session.add(GeoLocalidad(id_geo="555", departamento="PUNILLA", localidad="CHARBONIER", activo=False))
    await db_session.flush()

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            r = await c.get("/internal/geo/padron")
        assert r.status_code == 200
        por_id = {f["id_geo"]: f for f in r.json()}
        assert por_id["141"]["activo"] is True
        assert por_id["555"]["activo"] is False
        assert set(por_id["141"]) == {"id_geo", "departamento", "localidad", "lat_centro", "lon_centro", "activo"}
    finally:
        app.dependency_overrides.clear()
