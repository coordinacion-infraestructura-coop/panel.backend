"""Lectura de las filas de CC/CH/ML para la planificación de programas de svc-privada
(ADR-036, docs/files/spec-privada-planificacion-programas.md §6 y §14).

**Sólo lectura**: no agrega tablas, migraciones ni escrituras. Lo expone
`GET /internal/planificacion/lineas` (IAM-only, sólo `svc-privada@`). Lee en vivo de
`db_vivienda` (como ADR-030), no del snapshot de `resumen_territorial`: el snapshot filtra por
secretaría y no trae ni `ok_gob` ni la fecha de firma del convenio.

Una fila por entidad no borrada. Puede haber más de una por `id_geo` (Vivienda carga filas con el
nombre de la localidad modificado para distinguir programas), así que el caller las agrupa. Las
filas sin `localidad_id` se cuentan en `sin_id_geo` para que no se pierdan en silencio.

§14 (columnas vinculadas): cada programa publica un **catálogo cerrado** de campos (`CATALOGOS`)
que Privada puede elegir como columna de su planificación. Cada línea trae esos campos en
`campos`, y la respuesta trae el catálogo en `catalogo`. Nunca se exponen columnas que no estén
en el catálogo.
"""
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checklist_tecnico.estado_tecnico import estados_expediente_por_entidad
from app.checklist_tecnico.models import CatalogoEstadoExpediente
from app.cordoba_hogar.models import EstadoCordobaHogar, LocalidadCordobaHogar
from app.cordon_cuneta.models import EstadoCordonCuneta, MunicipioCordonCuneta
from app.mi_lugar.models import EstadoML, ProyectoML

CODIGO_CHECKLIST = {"cordon_cuneta": "cc", "cordoba_hogar": "ch", "mi_lugar": "ml"}

PROGRAMAS: dict[str, tuple[Any, Any]] = {
    "cordon_cuneta": (MunicipioCordonCuneta, EstadoCordonCuneta),
    "cordoba_hogar": (LocalidadCordobaHogar, EstadoCordobaHogar),
    "mi_lugar": (ProyectoML, EstadoML),
}

# Tipos: texto · texto_largo · numero · monto · si_no · fecha · estado ({label,bg,text_color}) ·
# convenio ({firmado, fecha}). Svc-privada agrega por tipo cuando hay varias filas por localidad.
_ESTADOS = [
    {"campo": "estado_general", "nombre": "Estado general", "tipo": "estado"},
    {"campo": "estado_juridico", "nombre": "Estado jurídico", "tipo": "estado"},
    {"campo": "estado_financiero", "nombre": "Estado financiero", "tipo": "estado"},
    {"campo": "estado_tecnico", "nombre": "Estado técnico (Checklist)", "tipo": "estado"},
]
CATALOGOS: dict[str, list[dict[str, str]]] = {
    "cordoba_hogar": [
        {"campo": "expediente", "nombre": "Expediente", "tipo": "texto"},
        {"campo": "fecha_anuncio", "nombre": "Fecha de anuncio", "tipo": "fecha"},
        {"campo": "monto", "nombre": "Monto", "tipo": "monto"},
        {"campo": "cantidad_viviendas", "nombre": "Viviendas", "tipo": "numero"},
        {"campo": "ok_gob", "nombre": "OK gobernador (panel)", "tipo": "si_no"},
        {"campo": "convenio", "nombre": "¿Convenio?", "tipo": "convenio"},
        *_ESTADOS,
        {"campo": "doc_exp", "nombre": "Doc. expediente", "tipo": "texto_largo"},
        {"campo": "obs", "nombre": "Observaciones (panel)", "tipo": "texto_largo"},
    ],
    "cordon_cuneta": [
        {"campo": "expediente", "nombre": "Expediente", "tipo": "texto"},
        {"campo": "monto", "nombre": "Monto", "tipo": "monto"},
        {"campo": "cordon_cuneta_ml", "nombre": "Cordón cuneta (ml)", "tipo": "numero"},
        {"campo": "adoquinado_m2", "nombre": "Adoquinado (m²)", "tipo": "numero"},
        {"campo": "ok_gob", "nombre": "OK gobernador (panel)", "tipo": "si_no"},
        *_ESTADOS,
        {"campo": "doc_exp", "nombre": "Doc. expediente", "tipo": "texto_largo"},
        {"campo": "obs", "nombre": "Observaciones (panel)", "tipo": "texto_largo"},
    ],
    "mi_lugar": [
        {"campo": "tipo", "nombre": "Tipo (exp/muni/prov)", "tipo": "texto"},
        {"campo": "proyecto", "nombre": "Proyecto", "tipo": "texto"},
        {"campo": "expediente", "nombre": "Expediente", "tipo": "texto"},
        {"campo": "responsable", "nombre": "Responsable", "tipo": "texto"},
        {"campo": "superficie", "nombre": "Superficie (ha)", "tipo": "numero"},
        {"campo": "lotes", "nombre": "Lotes", "tipo": "numero"},
        {"campo": "monto", "nombre": "Monto", "tipo": "monto"},
        {"campo": "valor_fiscal", "nombre": "Valor fiscal", "tipo": "monto"},
        {"campo": "costo_total_infra", "nombre": "Costo total de infraestructura", "tipo": "monto"},
        {"campo": "ok_gob", "nombre": "OK gobernador (panel)", "tipo": "si_no"},
        *_ESTADOS,
        {"campo": "obs", "nombre": "Observaciones (panel)", "tipo": "texto_largo"},
    ],
}


def _ok_gob(valor: str | None) -> bool | None:
    v = (valor or "").strip().upper()
    if v in ("SI", "SÍ"):
        return True
    if v == "NO":
        return False
    return None


def _num(v: Any) -> float | None:
    return float(v) if v is not None else None


def _texto(v: Any) -> str | None:
    t = (str(v).strip() if v is not None else "")
    return t or None


async def lineas(db: AsyncSession, programa: str) -> dict:
    entidad, estado = PROGRAMAS[programa]
    rows = (
        await db.execute(
            select(entidad, estado.label, estado.bg, estado.text_color)
            .outerjoin(estado, estado.id == entidad.estado_general)
            .where(entidad.deleted_at.is_(None))
        )
    ).all()
    # Catálogos de estados (jurídico/financiero salen de la misma tabla del panel; el técnico, del
    # "Estado del expediente" del Checklist — spec-estado-tecnico-desde-checklist.md).
    est_panel = {e.id: e for e in (await db.execute(select(estado))).scalars()}
    est_exp = {e.id: e.label for e in (await db.execute(select(CatalogoEstadoExpediente))).scalars()}
    # El checklist identifica al programa con su código corto (cc/ch/ml), no con el nombre largo.
    tecnico_por_entidad = await estados_expediente_por_entidad(db, CODIGO_CHECKLIST[programa])

    def _estado(eid: int | None) -> dict | None:
        e = est_panel.get(eid) if eid is not None else None
        return {"label": e.label, "bg": e.bg, "text_color": e.text_color} if e else None

    salida, sin_id_geo = [], 0
    for e, label, bg, fg in rows:
        if not e.localidad_id:
            sin_id_geo += 1
            continue
        # Sólo CH tiene la firma como dato propio (0046). En CC y ML queda null hasta que el área
        # defina qué dato cuenta como firma (spec §12.3): no se usa `ok_gob` como sustituto.
        firmado = getattr(e, "convenio_firmado", None)
        fecha_firma = e.fecha_firma_convenio.isoformat() if getattr(e, "fecha_firma_convenio", None) else None
        tec_id = tecnico_por_entidad.get(str(e.id))
        campos: dict[str, Any] = {
            "expediente": _texto(getattr(e, "expediente", None)),
            "monto": _num(e.monto),
            "ok_gob": _ok_gob(e.ok_gob),
            "estado_general": {"label": label, "bg": bg, "text_color": fg} if label else None,
            "estado_juridico": _estado(e.ejuridico),
            "estado_financiero": _estado(e.efinanciero),
            "estado_tecnico": {"label": est_exp[tec_id], "bg": None, "text_color": None} if tec_id in est_exp else None,
            "obs": _texto(e.obs),
        }
        if programa == "cordoba_hogar":
            campos.update({
                "fecha_anuncio": e.fecha_anuncio.isoformat() if e.fecha_anuncio else None,
                "cantidad_viviendas": e.cantidad_casas,
                "convenio": {"firmado": bool(firmado), "fecha": fecha_firma},
                "doc_exp": _texto(e.doc_exp),
            })
        elif programa == "cordon_cuneta":
            campos.update({
                "cordon_cuneta_ml": _num(e.cordon_cuneta_ml),
                "adoquinado_m2": _num(e.adoquinado_m2),
                "doc_exp": _texto(e.doc_exp),
            })
        else:  # mi_lugar
            campos.update({
                "tipo": _texto(e.tipo),
                "proyecto": _texto(e.nombre),
                "responsable": _texto(e.responsable),
                "superficie": _num(e.superficie),
                "lotes": e.lotes,
                "valor_fiscal": _num(e.valor_fiscal),
                "costo_total_infra": _num(e.costo_total_infra),
            })
        salida.append({
            "id_geo": e.localidad_id,
            "entidad_id": str(e.id),
            "estado_general": campos["estado_general"],
            "ok_gob": campos["ok_gob"],
            "convenio_firmado": bool(firmado) if firmado is not None else None,
            "fecha_firma_convenio": fecha_firma,
            "monto": campos["monto"],
            # Sólo CH carga viviendas por convenio (`cantidad_casas`); CC y ML → null.
            "cantidad_viviendas": getattr(e, "cantidad_casas", None),
            "campos": {c["campo"]: campos.get(c["campo"]) for c in CATALOGOS[programa]},
        })
    return {"programa": programa, "lineas": salida, "sin_id_geo": sin_id_geo, "catalogo": CATALOGOS[programa]}
