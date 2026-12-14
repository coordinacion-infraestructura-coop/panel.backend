"""Tests de integración para el módulo checklist_tecnico (panel editable DGV)."""
import uuid

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checklist_tecnico.models import (
    CatalogoEstadoExpediente,
    CatalogoItemEstado,
    CatalogoReparticion,
)
from app.cordoba_hogar.models import LocalidadCordobaHogar
from app.cordon_cuneta.models import MunicipioCordonCuneta
from app.mi_lugar.models import ProyectoML

BASE = "/api/v1/vivienda/checklist-tecnico"
CC_BASE = "/api/v1/vivienda/cordon-cuneta"
CH_BASE = "/api/v1/vivienda/cordoba-hogar"
ML_BASE = "/api/v1/vivienda/mi-lugar/proyectos"
PROGRAMAS_BASE = "/api/v1/vivienda/programas"

# Estado de la documentación: id inicial (menor orden) y el marcado es_completo.
ITEM_ESTADO_INICIAL = 1
ITEM_ESTADO_COMPLETO = 5


# ── Fixtures ───────────────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def catalogos(db_session: AsyncSession) -> None:
    """Mismo seed que la migración 0024 (9 estados de expediente + 3 reparticiones +
    5 estados de documentación)."""
    estados = [
        "A ESPERA de DOC.TÉCNICA", "RECHAZADO por M/C", "SIN AUTORIZACION MIN.GOB",
        "En CURSO en TÉCNICA", "COMPLETO en TÉCNICA", "En CURSO en TRIB.C",
        "APROBADO por TRIB.C", "OBRA en EJECUCIÓN", "OBRA TERMINADA",
    ]
    _excepcion = {"RECHAZADO por M/C", "SIN AUTORIZACION MIN.GOB"}
    for i, label in enumerate(estados, start=1):
        db_session.add(CatalogoEstadoExpediente(
            id=i, label=label, orden=i - 1, activo=True, en_ruta=label not in _excepcion,
        ))
    reparticiones = [
        "Dirección de Regularización de Obras y Proyectos",
        "Dirección Legal y Notarial",
        "Área Coordinación Administrativa",
    ]
    for i, label in enumerate(reparticiones, start=1):
        db_session.add(CatalogoReparticion(id=i, programa=None, label=label, orden=i - 1, activo=True))
    items_estado = [
        ("A ESPERA de DOC.TÉCNICA", False),
        ("DIR. JUR. LEGAL Y NOTARIAL", False),
        ("En Evaluación TÉCNICA", False),
        ("A corregir por M/C", False),
        ("Completo OK", True),
    ]
    for i, (label, es_completo) in enumerate(items_estado, start=1):
        db_session.add(CatalogoItemEstado(id=i, label=label, orden=i - 1, activo=True, es_completo=es_completo))
    await db_session.flush()


@pytest_asyncio.fixture
async def municipio_cc(db_session: AsyncSession) -> str:
    mid = str(uuid.uuid4())
    db_session.add(MunicipioCordonCuneta(
        id=mid, orden=1, municipio="Chazón", departamento="General San Martín",
        expediente="0423-080480/2026", monto=100_000_000,
    ))
    await db_session.flush()
    return mid


@pytest_asyncio.fixture
async def localidad_ch(db_session: AsyncSession) -> str:
    lid = str(uuid.uuid4())
    db_session.add(LocalidadCordobaHogar(
        id=lid, orden=1, localidad="Colonia Barge", departamento="Marcos Juárez",
        expediente="0423-079784/2026", monto=2_720_000_000, cantidad_casas=80,
    ))
    await db_session.flush()
    return lid


@pytest_asyncio.fixture
async def proyecto_ml(db_session: AsyncSession) -> str:
    pid = str(uuid.uuid4())
    db_session.add(ProyectoML(
        id=pid, tipo="exp", nombre="Predio Norte", localidad_nombre="Villa María",
        departamento="General San Martín", expediente="ML-001/2026", monto=50_000_000, lotes=20,
    ))
    await db_session.flush()
    return pid


# ── Catálogos ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_catalogos(client: AsyncClient, catalogos: None):
    r = await client.get(f"{BASE}/catalogos")
    assert r.status_code == 200
    data = r.json()
    assert len(data["estados_expediente"]) == 9
    assert data["estados_expediente"][0]["label"] == "A ESPERA de DOC.TÉCNICA"
    assert data["estados_expediente"][-1]["label"] == "OBRA TERMINADA"
    fuera_de_ruta = {e["label"] for e in data["estados_expediente"] if not e["en_ruta"]}
    assert fuera_de_ruta == {"RECHAZADO por M/C", "SIN AUTORIZACION MIN.GOB"}
    assert len(data["reparticiones"]) == 3
    assert len(data["items_estado"]) == 5
    assert data["items_estado"][0]["label"] == "A ESPERA de DOC.TÉCNICA"
    assert [e for e in data["items_estado"] if e["es_completo"]][0]["label"] == "Completo OK"
    assert set(data["items_por_programa"].keys()) == {"cc", "ch", "ml"}
    assert len(data["items_por_programa"]["cc"]) == 9
    assert len(data["items_por_programa"]["ch"]) == 14
    assert len(data["items_por_programa"]["ml"]) == 14
    item4 = next(i for i in data["items_por_programa"]["cc"] if i["item_num"] == 4)
    assert len(item4["sub_items"]) == 10
    item14_ml = next(i for i in data["items_por_programa"]["ml"] if i["item_num"] == 14)
    assert len(item14_ml["sub_items"]) == 6


# ── GET checklist — creación on-the-fly ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_checklist_crea_fila_on_the_fly(client: AsyncClient, municipio_cc: str, catalogos: None):
    r = await client.get(f"{BASE}/cc/{municipio_cc}")
    assert r.status_code == 200
    data = r.json()
    assert data["estado_expediente_id"] is None
    assert data["entidad"]["nombre"] == "Chazón"
    assert data["entidad"]["monto"] == 100_000_000
    # 9 items top-level + 10 sub-items del item 4 = 19
    assert len(data["items"]) == 19
    assert all(i["item_estado_id"] == ITEM_ESTADO_INICIAL for i in data["items"])
    assert all(i["item_estado_label"] == "A ESPERA de DOC.TÉCNICA" for i in data["items"])
    assert data["hitos"] is not None
    assert len(data["hitos"]) == 4
    assert "obs_obra" not in data
    assert data["estados_visitados"] == []


@pytest.mark.asyncio
async def test_get_checklist_es_idempotente(client: AsyncClient, municipio_cc: str, catalogos: None):
    r1 = await client.get(f"{BASE}/cc/{municipio_cc}")
    r2 = await client.get(f"{BASE}/cc/{municipio_cc}")
    assert r1.json()["items"] == r2.json()["items"]


@pytest.mark.asyncio
async def test_get_checklist_entidad_inexistente_404(client: AsyncClient, catalogos: None):
    r = await client.get(f"{BASE}/cc/{uuid.uuid4()}")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_get_checklist_ch_con_hitos(client: AsyncClient, localidad_ch: str, catalogos: None):
    """Los hitos de obra existen para los 3 programas desde la corrección DGV 2026-09."""
    r = await client.get(f"{BASE}/ch/{localidad_ch}")
    assert r.status_code == 200
    data = r.json()
    assert data["hitos"] is not None and len(data["hitos"]) == 4
    assert len(data["items"]) == 14
    hitos = {h["tipo"]: h for h in data["hitos"]}
    assert hitos["anticipo"]["monto"] == 1_360_000_000  # 50% de 2_720_000_000
    # v1.9.0: Córdoba Hogar es 50 / 25 / 20 / 5 (todos los convenios, nuevos y viejos)
    assert hitos["40"]["monto"] == 680_000_000
    assert hitos["70"]["monto"] == 544_000_000
    assert hitos["100"]["monto"] == 136_000_000
    assert sum(h["monto"] for h in hitos.values()) == 2_720_000_000


@pytest.mark.asyncio
async def test_hitos_self_heal_en_fila_preexistente(
    client: AsyncClient, db_session: AsyncSession, catalogos: None
):
    """Las 54 localidades CC sembradas por la migración 0022 tienen la fila de
    viv_checklist_tecnico pero NO las de viv_checklist_obra_hitos. El GET las completa."""
    from app.checklist_tecnico.models import ChecklistTecnico

    mid = str(uuid.uuid4())
    db_session.add(MunicipioCordonCuneta(
        id=mid, orden=9, municipio="Sin Hitos", departamento="X", monto=80_000_000,
    ))
    db_session.add(ChecklistTecnico(id=str(uuid.uuid4()), programa="cc", entidad_id=mid))
    await db_session.flush()

    r = await client.get(f"{BASE}/cc/{mid}")
    assert r.status_code == 200
    hitos = r.json()["hitos"]
    assert hitos is not None and len(hitos) == 4
    assert {h["tipo"] for h in hitos} == {"anticipo", "40", "70", "100"}
    assert next(h for h in hitos if h["tipo"] == "anticipo")["monto"] == 40_000_000  # 50% de 80M

    # idempotente: un segundo GET no duplica
    r2 = await client.get(f"{BASE}/cc/{mid}")
    assert len(r2.json()["hitos"]) == 4


@pytest.mark.asyncio
async def test_get_checklist_ml_item14_con_6_subitems(client: AsyncClient, proyecto_ml: str, catalogos: None):
    r = await client.get(f"{BASE}/ml/{proyecto_ml}")
    assert r.status_code == 200
    data = r.json()
    # 14 items top-level (incluye el ítem 14 "padre") + 6 sub-items del ítem 14 = 20
    assert len(data["items"]) == 20
    sub_items_14 = [i for i in data["items"] if i["item_num"] == 14 and i["sub_item_num"] is not None]
    assert len(sub_items_14) == 6
    assert data["hitos"] is not None and len(data["hitos"]) == 4


# ── Actualizar ítems ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_actualizar_item_persiste_estado(client: AsyncClient, municipio_cc: str, catalogos: None):
    await client.get(f"{BASE}/cc/{municipio_cc}")  # crea la fila
    r = await client.patch(f"{BASE}/cc/{municipio_cc}/items/1", json={"item_estado_id": ITEM_ESTADO_COMPLETO})
    assert r.status_code == 200
    item1 = next(i for i in r.json()["items"] if i["item_num"] == 1 and i["sub_item_num"] is None)
    assert item1["item_estado_id"] == ITEM_ESTADO_COMPLETO
    assert item1["item_estado_label"] == "Completo OK"


@pytest.mark.asyncio
async def test_actualizar_subitem_persiste_estado(client: AsyncClient, municipio_cc: str, catalogos: None):
    r = await client.patch(f"{BASE}/cc/{municipio_cc}/items/4", json={"item_estado_id": 4, "sub_item_num": 3})
    assert r.status_code == 200
    sub3 = next(i for i in r.json()["items"] if i["item_num"] == 4 and i["sub_item_num"] == 3)
    assert sub3["item_estado_id"] == 4
    # El item 4 "padre" (sub_item_num null) no debe verse afectado
    padre = next(i for i in r.json()["items"] if i["item_num"] == 4 and i["sub_item_num"] is None)
    assert padre["item_estado_id"] == ITEM_ESTADO_INICIAL


@pytest.mark.asyncio
async def test_actualizar_item_inexistente_404(client: AsyncClient, municipio_cc: str, catalogos: None):
    r = await client.patch(f"{BASE}/cc/{municipio_cc}/items/999", json={"item_estado_id": ITEM_ESTADO_COMPLETO})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_actualizar_item_estado_inexistente_404(client: AsyncClient, municipio_cc: str, catalogos: None):
    r = await client.patch(f"{BASE}/cc/{municipio_cc}/items/1", json={"item_estado_id": 999})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_actualizar_item_estado_no_numerico_422(client: AsyncClient, municipio_cc: str, catalogos: None):
    r = await client.patch(f"{BASE}/cc/{municipio_cc}/items/1", json={"item_estado_id": "no_existe"})
    assert r.status_code == 422


# ── Actualizar estado / repartición / fecha / obs de obra ─────────────────────

@pytest.mark.asyncio
async def test_actualizar_estado_expediente(client: AsyncClient, municipio_cc: str, catalogos: None):
    r = await client.patch(f"{BASE}/cc/{municipio_cc}", json={"estado_expediente_id": 4, "reparticion_id": 1})
    assert r.status_code == 200
    data = r.json()
    assert data["estado_expediente_id"] == 4
    assert data["estado_expediente_label"] == "En CURSO en TÉCNICA"
    assert data["reparticion_id"] == 1
    assert data["estados_visitados"] == [4]


@pytest.mark.asyncio
async def test_estados_visitados_registra_solo_lo_transitado(
    client: AsyncClient, municipio_cc: str, catalogos: None
):
    """El stepper marca ✓ un estado de excepción SOLO si el expediente lo transitó de verdad."""
    # Camino regular: A ESPERA (1) -> En CURSO en TÉCNICA (4) -> COMPLETO en TÉCNICA (5)
    await client.patch(f"{BASE}/cc/{municipio_cc}", json={"estado_expediente_id": 1})
    await client.patch(f"{BASE}/cc/{municipio_cc}", json={"estado_expediente_id": 4})
    r = await client.patch(f"{BASE}/cc/{municipio_cc}", json={"estado_expediente_id": 5})
    # NO incluye "RECHAZADO por M/C" (2) ni "SIN AUTORIZACION MIN.GOB" (3)
    assert set(r.json()["estados_visitados"]) == {1, 4, 5}

    # Ahora sí pasa por RECHAZADO por M/C (2) y vuelve a En CURSO en TÉCNICA (4)
    await client.patch(f"{BASE}/cc/{municipio_cc}", json={"estado_expediente_id": 2})
    r2 = await client.patch(f"{BASE}/cc/{municipio_cc}", json={"estado_expediente_id": 4})
    assert set(r2.json()["estados_visitados"]) == {1, 2, 4, 5}
    assert r2.json()["estado_expediente_id"] == 4  # vuelve al camino regular

    # re-setear el mismo estado no duplica el historial
    r3 = await client.patch(f"{BASE}/cc/{municipio_cc}", json={"estado_expediente_id": 4})
    assert set(r3.json()["estados_visitados"]) == {1, 2, 4, 5}


@pytest.mark.asyncio
async def test_actualizar_estado_expediente_inexistente_404(client: AsyncClient, municipio_cc: str, catalogos: None):
    r = await client.patch(f"{BASE}/cc/{municipio_cc}", json={"estado_expediente_id": 999})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_obs_obra_es_bitacora_con_usuario_e_independiente_de_los_pedidos(
    client: AsyncClient, municipio_cc: str, catalogos: None
):
    # dos entradas fechadas, se listan más nueva primero
    r1 = await client.post(
        f"{BASE}/cc/{municipio_cc}/obs-obra",
        json={"descripcion": "Certificado 40% aprobado en visita.", "fecha": "2026-09-03"},
    )
    assert r1.status_code == 201
    assert r1.json()["descripcion"] == "Certificado 40% aprobado en visita."
    assert r1.json()["created_by"] == "admin@test.com"  # queda registrado el usuario

    await client.post(
        f"{BASE}/cc/{municipio_cc}/obs-obra",
        json={"descripcion": "Se inicia obra.", "fecha": "2026-09-10"},
    )
    r_list = await client.get(f"{BASE}/cc/{municipio_cc}/obs-obra")
    assert r_list.status_code == 200
    fechas = [o["fecha"] for o in r_list.json()]
    assert fechas == ["2026-09-10", "2026-09-03"]

    # independientes de las observaciones del expediente (pedidos)
    r_ped = await client.get(f"{BASE}/cc/{municipio_cc}/pedidos")
    assert r_ped.status_code == 200
    assert r_ped.json() == []


@pytest.mark.asyncio
async def test_obs_obra_disponible_en_ch_y_ml(
    client: AsyncClient, localidad_ch: str, proyecto_ml: str, catalogos: None
):
    for programa, ent in (("ch", localidad_ch), ("ml", proyecto_ml)):
        r = await client.post(
            f"{BASE}/{programa}/{ent}/obs-obra",
            json={"descripcion": "obs", "fecha": "2026-09-01"},
        )
        assert r.status_code == 201, (programa, r.text)


@pytest.mark.asyncio
async def test_obs_obra_consulta_no_escribe(
    client_consulta: AsyncClient, municipio_cc: str, catalogos: None
):
    r = await client_consulta.post(
        f"{BASE}/cc/{municipio_cc}/obs-obra",
        json={"descripcion": "x", "fecha": "2026-09-01"},
    )
    assert r.status_code == 403


# ── Hitos de obra ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_hitos_calculan_sobre_convenio(client: AsyncClient, municipio_cc: str, catalogos: None):
    r = await client.get(f"{BASE}/cc/{municipio_cc}")
    hitos = {h["tipo"]: h for h in r.json()["hitos"]}
    assert hitos["anticipo"]["monto"] == 50_000_000  # 50% de 100_000_000
    assert hitos["40"]["monto"] == 25_000_000
    assert hitos["70"]["monto"] == 25_000_000
    assert hitos["100"]["monto"] == 0


@pytest.mark.asyncio
async def test_hito_recalcula_sobre_monto_vigente_no_congelado(
    client: AsyncClient, db_session: AsyncSession, municipio_cc: str, catalogos: None
):
    """Confirmado por el usuario: un hito ya acreditado refleja el monto ACTUAL del convenio,
    no uno congelado al momento de acreditarlo."""
    r = await client.patch(f"{BASE}/cc/{municipio_cc}/hitos/anticipo", json={"fecha_acreditado": "2026-05-08"})
    assert r.status_code == 200
    assert next(h for h in r.json()["hitos"] if h["tipo"] == "anticipo")["monto"] == 50_000_000

    municipio = await db_session.get(MunicipioCordonCuneta, municipio_cc)
    municipio.monto = 200_000_000
    await db_session.flush()

    r2 = await client.get(f"{BASE}/cc/{municipio_cc}")
    hito = next(h for h in r2.json()["hitos"] if h["tipo"] == "anticipo")
    assert hito["monto"] == 100_000_000  # recalculado sobre el monto nuevo
    assert hito["fecha_acreditado"] == "2026-05-08"  # la fecha ya cargada no se pierde


@pytest.mark.asyncio
async def test_hito_fecha_puede_cargarse_y_vaciarse(client: AsyncClient, municipio_cc: str, catalogos: None):
    """Las fechas de certificados se cargan solo tras la visita de obra → deben poder quedar vacías."""
    r_set = await client.patch(f"{BASE}/cc/{municipio_cc}/hitos/40", json={"fecha_acreditado": "2026-06-01"})
    assert r_set.status_code == 200
    assert next(h for h in r_set.json()["hitos"] if h["tipo"] == "40")["fecha_acreditado"] == "2026-06-01"

    r_clear = await client.patch(f"{BASE}/cc/{municipio_cc}/hitos/40", json={"fecha_acreditado": None})
    assert r_clear.status_code == 200
    assert next(h for h in r_clear.json()["hitos"] if h["tipo"] == "40")["fecha_acreditado"] is None


@pytest.mark.asyncio
async def test_hito_ok_para_ch_y_ml(client: AsyncClient, localidad_ch: str, proyecto_ml: str, catalogos: None):
    r_ch = await client.patch(f"{BASE}/ch/{localidad_ch}/hitos/anticipo", json={"fecha_acreditado": "2026-05-08"})
    assert r_ch.status_code == 200
    assert next(h for h in r_ch.json()["hitos"] if h["tipo"] == "anticipo")["monto"] == 1_360_000_000

    r_ml = await client.patch(f"{BASE}/ml/{proyecto_ml}/hitos/anticipo", json={"fecha_acreditado": "2026-05-08"})
    assert r_ml.status_code == 200
    assert next(h for h in r_ml.json()["hitos"] if h["tipo"] == "anticipo")["monto"] == 25_000_000


@pytest.mark.asyncio
async def test_hito_tipo_desconocido_422(client: AsyncClient, municipio_cc: str, catalogos: None):
    r = await client.patch(f"{BASE}/cc/{municipio_cc}/hitos/99", json={"fecha_acreditado": "2026-05-08"})
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_audit_resource_id_cabe_en_varchar36(client: AsyncClient, municipio_cc: str, catalogos: None):
    """viv_audit_log.resource_id es VARCHAR(36) (no lo enforcea SQLite ni el mock de log_audit
    en tests, pero sí Postgres en prod). El detalle del ítem/hito va en payload, no en resource_id."""
    from app.checklist_tecnico import service as chk_service

    await client.patch(f"{BASE}/cc/{municipio_cc}/items/1", json={"item_estado_id": ITEM_ESTADO_COMPLETO})
    await client.patch(f"{BASE}/cc/{municipio_cc}/items/4", json={"item_estado_id": 4, "sub_item_num": 3})
    await client.patch(f"{BASE}/cc/{municipio_cc}/hitos/anticipo", json={"fecha_acreditado": "2026-06-01"})

    assert chk_service.log_audit.call_count >= 3
    for call in chk_service.log_audit.call_args_list:
        rid = call.kwargs["resource_id"]
        assert len(rid) <= 36, f"resource_id no entra en VARCHAR(36) ({len(rid)}): {rid!r}"


# ── Permisos — TecnicoDGV ve Tablero + Checklist, NUNCA los paneles completos ──

@pytest.mark.asyncio
async def test_tecnico_dgv_accede_a_checklist_y_tablero(
    client_tecnico_dgv: AsyncClient, municipio_cc: str, catalogos: None
):
    r_checklist = await client_tecnico_dgv.get(f"{BASE}/cc/{municipio_cc}")
    assert r_checklist.status_code == 200
    r_tablero = await client_tecnico_dgv.get(PROGRAMAS_BASE)
    assert r_tablero.status_code == 200


@pytest.mark.asyncio
async def test_tecnico_dgv_bloqueado_en_paneles_completos(
    client_tecnico_dgv: AsyncClient, municipio_cc: str, localidad_ch: str, proyecto_ml: str
):
    assert (await client_tecnico_dgv.get(CC_BASE)).status_code == 403
    assert (await client_tecnico_dgv.get(CH_BASE)).status_code == 403
    assert (await client_tecnico_dgv.get(ML_BASE)).status_code == 403


@pytest.mark.asyncio
async def test_tecnico_dgv_puede_escribir_checklist(client_tecnico_dgv: AsyncClient, municipio_cc: str, catalogos: None):
    r = await client_tecnico_dgv.patch(f"{BASE}/cc/{municipio_cc}/items/1", json={"item_estado_id": ITEM_ESTADO_COMPLETO})
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_consulta_no_puede_escribir_checklist(client_consulta: AsyncClient, municipio_cc: str, catalogos: None):
    r = await client_consulta.patch(f"{BASE}/cc/{municipio_cc}/items/1", json={"item_estado_id": ITEM_ESTADO_COMPLETO})
    assert r.status_code == 403


# ── Selector de entidades (spec §6, enmienda 1.1.0) ───────────────────────────

@pytest.mark.asyncio
async def test_listar_entidades_devuelve_las_3_fuentes(
    client_tecnico_dgv: AsyncClient, municipio_cc: str, localidad_ch: str, proyecto_ml: str
):
    r = await client_tecnico_dgv.get(f"{BASE}/entidades")
    assert r.status_code == 200
    data = r.json()
    by_prog = {(e["programa"], e["id"]): e for e in data}
    assert by_prog[("cc", municipio_cc)]["nombre"] == "Chazón"
    assert by_prog[("cc", municipio_cc)]["departamento"] == "General San Martín"
    assert by_prog[("ch", localidad_ch)]["nombre"] == "Colonia Barge"
    assert by_prog[("ml", proyecto_ml)]["nombre"] == "Predio Norte"
    assert {e["programa"] for e in data} == {"cc", "ch", "ml"}


@pytest.mark.asyncio
async def test_listar_entidades_omite_borradas(
    client_tecnico_dgv: AsyncClient, db_session: AsyncSession, municipio_cc: str
):
    from datetime import datetime, timezone

    borrado = str(uuid.uuid4())
    db_session.add(MunicipioCordonCuneta(
        id=borrado, orden=2, municipio="Borrada", departamento="X",
        deleted_at=datetime.now(timezone.utc),
    ))
    await db_session.flush()
    r = await client_tecnico_dgv.get(f"{BASE}/entidades")
    ids = {e["id"] for e in r.json()}
    assert municipio_cc in ids
    assert borrado not in ids


@pytest.mark.asyncio
async def test_listar_entidades_invitado_403(client_invitado: AsyncClient):
    assert (await client_invitado.get(f"{BASE}/entidades")).status_code == 403


@pytest.mark.asyncio
async def test_listar_entidades_expone_id_geo_resuelto(
    client_tecnico_dgv: AsyncClient, db_session: AsyncSession, municipio_cc: str
):
    """ADR-024: el frontend agrupa por id_geo cuando está disponible — el
    selector debe exponerlo."""
    municipio = (await db_session.execute(
        select(MunicipioCordonCuneta).where(MunicipioCordonCuneta.id == municipio_cc)
    )).scalar_one()
    municipio.localidad_id = "109"
    await db_session.flush()

    r = await client_tecnico_dgv.get(f"{BASE}/entidades")
    assert r.status_code == 200
    entidad = next(e for e in r.json() if e["id"] == municipio_cc)
    assert entidad["id_geo"] == "109"


# ── Observaciones (pedidos) vía checklist — TecnicoDGV no puede pegarle a /{programa}/{id}/pedidos ──

@pytest.mark.asyncio
async def test_tecnico_dgv_crea_y_lista_observacion_cc(
    client_tecnico_dgv: AsyncClient, municipio_cc: str, catalogos: None
):
    r_create = await client_tecnico_dgv.post(
        f"{BASE}/cc/{municipio_cc}/pedidos",
        json={"descripcion": "Falta el estudio de suelo", "fecha_pedido": "2026-08-31"},
    )
    assert r_create.status_code == 201
    assert r_create.json()["descripcion"] == "Falta el estudio de suelo"

    r_list = await client_tecnico_dgv.get(f"{BASE}/cc/{municipio_cc}/pedidos")
    assert r_list.status_code == 200
    assert len(r_list.json()) == 1

    # el endpoint de panel completo sigue vedado para el rol
    assert (await client_tecnico_dgv.get(f"{CC_BASE}/{municipio_cc}/pedidos")).status_code == 403


@pytest.mark.asyncio
async def test_observacion_checklist_ml_y_ch(
    client_tecnico_dgv: AsyncClient, localidad_ch: str, proyecto_ml: str
):
    for programa, ent in (("ch", localidad_ch), ("ml", proyecto_ml)):
        r = await client_tecnico_dgv.post(
            f"{BASE}/{programa}/{ent}/pedidos",
            json={"descripcion": "obs", "fecha_pedido": "2026-08-31"},
        )
        assert r.status_code == 201, (programa, r.text)


@pytest.mark.asyncio
async def test_observacion_checklist_entidad_inexistente_404(
    client_tecnico_dgv: AsyncClient
):
    r = await client_tecnico_dgv.get(f"{BASE}/cc/{uuid.uuid4()}/pedidos")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_observacion_checklist_consulta_no_escribe(
    client_consulta: AsyncClient, municipio_cc: str
):
    r = await client_consulta.post(
        f"{BASE}/cc/{municipio_cc}/pedidos",
        json={"descripcion": "x", "fecha_pedido": "2026-08-31"},
    )
    assert r.status_code == 403


# ── Admin de catálogos ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_admin_crear_estado_expediente(client: AsyncClient, catalogos: None):
    r = await client.post(f"{BASE}/admin/estado-expediente", json={"label": "Nuevo Estado", "orden": 9})
    assert r.status_code == 201
    assert r.json()["label"] == "Nuevo Estado"
    assert r.json()["en_ruta"] is True  # por defecto, parte del camino


@pytest.mark.asyncio
async def test_admin_estado_expediente_en_ruta_editable(client: AsyncClient, catalogos: None):
    r = await client.patch(f"{BASE}/admin/estado-expediente/1", json={"en_ruta": False})
    assert r.status_code == 200
    assert r.json()["en_ruta"] is False
    cat = (await client.get(f"{BASE}/catalogos")).json()
    assert next(e for e in cat["estados_expediente"] if e["id"] == 1)["en_ruta"] is False


@pytest.mark.asyncio
async def test_admin_estado_expediente_403_para_no_admin(client_tecnico_dgv: AsyncClient, catalogos: None):
    r = await client_tecnico_dgv.post(f"{BASE}/admin/estado-expediente", json={"label": "X", "orden": 9})
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_admin_estado_expediente_403_para_operador(client_operador: AsyncClient, catalogos: None):
    r = await client_operador.post(f"{BASE}/admin/estado-expediente", json={"label": "X", "orden": 9})
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_admin_crear_reparticion_con_programa(client: AsyncClient, catalogos: None):
    r = await client.post(f"{BASE}/admin/reparticion", json={"label": "Solo CH", "orden": 3, "programa": "ch"})
    assert r.status_code == 201
    assert r.json()["programa"] == "ch"


@pytest.mark.asyncio
async def test_admin_actualizar_reparticion(client: AsyncClient, catalogos: None):
    r = await client.patch(f"{BASE}/admin/reparticion/1", json={"activo": False})
    assert r.status_code == 200
    assert r.json()["activo"] is False


@pytest.mark.asyncio
async def test_admin_crear_item_estado(client: AsyncClient, catalogos: None):
    r = await client.post(
        f"{BASE}/admin/item-estado",
        json={"label": "En pausa", "orden": 5, "bg": "#fee2e2", "text_color": "#991b1b"},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["label"] == "En pausa"
    assert body["bg"] == "#fee2e2"
    assert body["es_completo"] is False
    # aparece en el catálogo
    cat = (await client.get(f"{BASE}/catalogos")).json()
    assert any(e["label"] == "En pausa" for e in cat["items_estado"])


@pytest.mark.asyncio
async def test_admin_actualizar_item_estado(client: AsyncClient, catalogos: None):
    r = await client.patch(f"{BASE}/admin/item-estado/3", json={"label": "En evaluación técnica (rev.)", "activo": False})
    assert r.status_code == 200
    assert r.json()["label"] == "En evaluación técnica (rev.)"
    assert r.json()["activo"] is False


@pytest.mark.asyncio
async def test_admin_item_estado_403_para_no_admin(
    client_tecnico_dgv: AsyncClient, client_operador: AsyncClient, catalogos: None
):
    for c in (client_tecnico_dgv, client_operador):
        r = await c.post(f"{BASE}/admin/item-estado", json={"label": "X", "orden": 5})
        assert r.status_code == 403


@pytest.mark.asyncio
async def test_admin_item_estado_inexistente_404(client: AsyncClient, catalogos: None):
    r = await client.patch(f"{BASE}/admin/item-estado/999", json={"label": "X"})
    assert r.status_code == 404


# ── v1.7.0: secciones de documentación y corrección de observaciones (§6-ter) ──────

@pytest.mark.asyncio
async def test_catalogo_items_cc_dividido_en_secciones(client: AsyncClient, catalogos: None):
    items = (await client.get(f"{BASE}/catalogos")).json()["items_por_programa"]
    cc = items["cc"]
    assert {i["seccion"] for i in cc} == {"legal_financiera"}          # ítems 1-9, incluido el 4
    item4 = next(i for i in cc if i["item_num"] == 4)
    assert len(item4["sub_items"]) == 10
    assert {s["seccion"] for s in item4["sub_items"]} == {"tecnica"}  # detalle técnico
    # CH y ML no se dividen hasta que el área lo defina
    assert {i["seccion"] for i in items["ch"]} == {None}
    assert {i["seccion"] for i in items["ml"]} == {None}


@pytest.mark.asyncio
async def test_corregir_observacion_expediente_marca_editado(
    client: AsyncClient, municipio_cc: str, catalogos: None
):
    creada = (await client.post(
        f"{BASE}/cc/{municipio_cc}/pedidos",
        json={"descripcion": "Falta estudio de suleo", "fecha_pedido": "2026-08-31"},
    )).json()
    assert creada["editado_at"] is None

    r = await client.patch(
        f"{BASE}/cc/{municipio_cc}/pedidos/{creada['id']}",
        json={"descripcion": "  Falta estudio de suelo  ", "fecha_pedido": "2026-09-01"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["descripcion"] == "Falta estudio de suelo"
    assert body["fecha_pedido"] == "2026-09-01"
    assert body["editado_at"] is not None
    assert body["editado_por"] == "admin@test.com"
    assert body["created_at"][:26] == creada["created_at"][:26]  # la carga original no cambia (SQLite pierde la tz)

    # la lista (y por herencia la de los paneles) trae la marca
    lista = (await client.get(f"{CC_BASE}/{municipio_cc}/pedidos")).json()
    assert lista[0]["editado_por"] == "admin@test.com"


@pytest.mark.asyncio
async def test_corregir_observacion_sin_cambios_no_marca(
    client: AsyncClient, localidad_ch: str, catalogos: None
):
    creada = (await client.post(
        f"{BASE}/ch/{localidad_ch}/pedidos", json={"descripcion": "igual", "fecha_pedido": "2026-08-31"},
    )).json()
    r = await client.patch(f"{BASE}/ch/{localidad_ch}/pedidos/{creada['id']}", json={"descripcion": "igual"})
    assert r.status_code == 200
    assert r.json()["editado_at"] is None


@pytest.mark.asyncio
async def test_corregir_observacion_vacia_422(client: AsyncClient, proyecto_ml: str, catalogos: None):
    creada = (await client.post(
        f"{BASE}/ml/{proyecto_ml}/pedidos", json={"descripcion": "algo", "fecha_pedido": "2026-08-31"},
    )).json()
    r = await client.patch(f"{BASE}/ml/{proyecto_ml}/pedidos/{creada['id']}", json={"descripcion": "   "})
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_corregir_observacion_de_otra_entidad_404(
    client: AsyncClient, municipio_cc: str, localidad_ch: str, catalogos: None
):
    creada = (await client.post(
        f"{BASE}/cc/{municipio_cc}/pedidos", json={"descripcion": "algo", "fecha_pedido": "2026-08-31"},
    )).json()
    # mismo id, pero pedido por otro programa/entidad
    r = await client.patch(f"{BASE}/ch/{localidad_ch}/pedidos/{creada['id']}", json={"descripcion": "x"})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_corregir_comunicacion_de_infraestructura_403(
    client: AsyncClient, db_session: AsyncSession, municipio_cc: str, catalogos: None
):
    from datetime import date

    from app.cordon_cuneta.models import PedidoCordonCuneta

    p = PedidoCordonCuneta(
        municipio_id=municipio_cc, descripcion="comunicación de infra",
        fecha_pedido=date(2026, 9, 1), secretaria="infraestructura",
    )
    db_session.add(p)
    await db_session.flush()
    r = await client.patch(f"{BASE}/cc/{municipio_cc}/pedidos/{p.id}", json={"descripcion": "cambiada"})
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "OBSERVACION_OTRA_SECRETARIA"


@pytest.mark.asyncio
async def test_tecnico_dgv_corrige_observacion_de_obra(
    client_tecnico_dgv: AsyncClient, municipio_cc: str, catalogos: None
):
    creada = (await client_tecnico_dgv.post(
        f"{BASE}/cc/{municipio_cc}/obs-obra", json={"descripcion": "Certifcado 40%", "fecha": "2026-09-03"},
    )).json()
    r = await client_tecnico_dgv.patch(
        f"{BASE}/cc/{municipio_cc}/obs-obra/{creada['id']}", json={"descripcion": "Certificado 40%"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["descripcion"] == "Certificado 40%"
    assert r.json()["fecha"] == "2026-09-03"
    assert r.json()["editado_at"] is not None


@pytest.mark.asyncio
async def test_corregir_obs_obra_de_otra_entidad_404(
    client: AsyncClient, municipio_cc: str, localidad_ch: str, catalogos: None
):
    creada = (await client.post(
        f"{BASE}/cc/{municipio_cc}/obs-obra", json={"descripcion": "x", "fecha": "2026-09-03"},
    )).json()
    r = await client.patch(f"{BASE}/ch/{localidad_ch}/obs-obra/{creada['id']}", json={"descripcion": "y"})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_consulta_no_corrige_observaciones(
    client_consulta: AsyncClient, municipio_cc: str, catalogos: None
):
    r1 = await client_consulta.patch(f"{BASE}/cc/{municipio_cc}/pedidos/{uuid.uuid4()}", json={"descripcion": "x"})
    r2 = await client_consulta.patch(f"{BASE}/cc/{municipio_cc}/obs-obra/{uuid.uuid4()}", json={"descripcion": "x"})
    assert r1.status_code == 403
    assert r2.status_code == 403
