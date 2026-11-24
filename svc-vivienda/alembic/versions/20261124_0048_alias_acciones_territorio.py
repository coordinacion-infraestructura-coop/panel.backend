"""22 alias de grafía para la fuente Acciones en Territorio (svc-datos-externos, ADR-037)

Investigación sobre las localidades del tablero provincial
`acciones-territorio.vercel.app` con 10 o más acciones que el resolvedor no
encuentra hoy (relevamiento del 2026-11-24,
docs/files/spec-datos-externos-acciones-territorio.md §1.5 y §4.4). Cada una
tiene un único candidato en el padrón dentro del mismo departamento; se
validaron contra `GET /internal/geo/padron` de producción y se descartaron las
que `candidatos_localidad` ya resuelve (Los Chañaritos (C. D. E.), Villa
Sarmiento (G.R) y (S.A)).

- Todos los alias van **acotados al departamento** (`departamento_normalizado`),
  nunca globales: varias son homónimas en otros departamentos.
- Cuatro son de confianza media (lo dice el motivo).
- Solo se insertan si no existe ya un alias vigente para el mismo texto, en el
  mismo departamento o global (índice único `uq_geo_alias_manual_texto_departamento`).
- No hace backfill de CC/CH/ML: son grafías de esta fuente; ningún panel de
  Vivienda las usa hoy.

Revision ID: 0048
Revises: 0047
Create Date: 2026-11-24
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

from app.geo.matching import normalize_departamento, normalize_name

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

ORIGEN = "acciones_territorio"
_MEDIA = "confianza media — "

# (texto en la fuente, departamento en la fuente, id_geo, motivo)
ALIAS: list[tuple[str, str, str, str]] = [
    ("MIRAMAR DE ANSENUZA", "SAN JUSTO", "289", "nombre actual (2022) de Miramar"),
    ("CORRAL DE BUSTOS IFFLINGER", "MARCOS JUAREZ", "107", "nombre completo; el padrón dice Corral de Bustos"),
    ("SATURNINO MARIA LASPIUR", "SAN JUSTO", "296", "abreviado en el padrón (Saturnino M. Laspiur)"),
    ("JAMES CRAIK", "TERCERO ARRIBA", "327", "grafía del padrón: James Craick"),
    ("BRINKMANN", "SAN JUSTO", "269", "grafía del padrón: Brinckmann"),
    ("VILLA DE MARIA", "RIO SECO", "221", "el padrón agrega 'de Río Seco'"),
    ("SAN MARCOS SIERRAS", "CRUZ DEL EJE", "45", "plural en la fuente, singular en el padrón"),
    ("CRUZ CAÑA", "CRUZ DEL EJE", "535", "el padrón dice Cruz de Caña"),
    ("ESTACION GENERAL PAZ", "COLON", "26", _MEDIA + "el padrón dice General Paz (única en Colón)"),
    ("COSTASACATE", "RIO SEGUNDO", "228", "junto en la fuente, separado en el padrón (Costa Sacate)"),
    ("PUNTA DE AGUA", "TERCERO ARRIBA", "334", "de/del (Punta del Agua)"),
    ("BOUWER", "SANTA MARIA", "303", "grafía del padrón: Bower"),
    ("COLONIA CUATRO ESQUINAS", "RIO PRIMERO", "200", "el padrón agrega 'Las'"),
    ("LAS CALERAS DE CALAMUCHITA", "CALAMUCHITA", "8", _MEDIA + "el padrón dice Las Caleras"),
    ("VILLA CANDELARIA NORTE", "RIO SECO", "220", "el padrón dice Villa Candelaria"),
    ("MONTECRISTO", "RIO PRIMERO", "392", "junto en la fuente, separado en el padrón (Monte Cristo)"),
    ("EUFRACIO LOZA", "RIO SECO", "558", "c/s (Eufrasio Loza)"),
    ("LUCIO VICTORIO MANSILLA", "TULUMBA", "350", "abreviado en el padrón (Lucio V. Mansilla)"),
    ("ARROYO LOS PATOS", "SAN ALBERTO", "511", "el padrón agrega 'de' (Arroyo de los Patos)"),
    ("CAÑADA DEL SAUCE", "CALAMUCHITA", "510", _MEDIA + "el padrón dice Villa Cañada del Sauce"),
    ("PACHECO DE MELO", "JUAREZ CELMAN", "96", "el padrón dice Estación Pacheco de Melo"),
    ("JUAREZ CELMAN", "COLON", "27", _MEDIA + "localidad, no el departamento homónimo: Estación Juárez Celman"),
]


def upgrade() -> None:
    conn = op.get_bind()
    now = datetime.now(timezone.utc)
    for texto, dep, id_geo, motivo in ALIAS:
        t_norm, d_norm = normalize_name(texto), normalize_departamento(dep)
        ya = conn.execute(
            sa.text(
                "SELECT 1 FROM viv_geo_alias_manual WHERE deleted_at IS NULL "
                "AND texto_normalizado = :t AND departamento_normalizado IN (:d, '')"
            ),
            {"t": t_norm, "d": d_norm},
        ).first()
        if ya:
            continue
        conn.execute(
            sa.text(
                "INSERT INTO viv_geo_alias_manual "
                "(id, texto_normalizado, departamento_normalizado, texto_original, id_geo, motivo, origen, created_at, created_by) "
                "VALUES (:id, :t, :d, :orig, :id_geo, :motivo, :origen, :now, :by)"
            ),
            {"id": str(uuid.uuid4()), "t": t_norm, "d": d_norm, "orig": texto, "id_geo": id_geo,
             "motivo": motivo, "origen": ORIGEN, "now": now, "by": "migracion_0048"},
        )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text("DELETE FROM viv_geo_alias_manual WHERE origen = :o AND created_by = 'migracion_0048'"),
        {"o": ORIGEN},
    )
