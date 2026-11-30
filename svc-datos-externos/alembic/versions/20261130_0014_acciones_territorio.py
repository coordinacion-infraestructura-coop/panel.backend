"""Acciones en Territorio: espejo del tablero provincial (ADR-037)

Tablas `ext_at_*` (docs/files/spec-datos-externos-acciones-territorio.md §3). A diferencia
de los espejos de planillas, acá hay `deleted_at`: las filas se conservan, se actualizan en
el lugar y se dan de baja lógica. Siembra las 25 reglas de eje de §6.2 (aprobadas por el
usuario el 2026-11-24).

Sin datos de acciones: los llena la primera corrida de
`POST /internal/datos-externos/acciones-territorio/sync`.

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-30
"""
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

from app.acciones_territorio.ejes import REGLAS_SEMILLA

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

_MONTO = sa.Numeric(18, 2)
_TZ = sa.DateTime(timezone=True)


def _ts() -> list[sa.Column]:
    return [
        sa.Column("created_at", _TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", _TZ, nullable=False, server_default=sa.func.now()),
    ]


def _id() -> sa.Column:
    return sa.Column("id", sa.Integer, primary_key=True, autoincrement=True)


def _vistas() -> list[sa.Column]:
    return [
        sa.Column("primera_vez", _TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("ultima_vez", _TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", _TZ),
    ]


def upgrade() -> None:
    reglas = op.create_table(
        "ext_at_eje_regla",
        _id(),
        sa.Column("ministerio", sa.String(80), nullable=False),
        sa.Column("tipo", sa.String(150)),
        sa.Column("eje", sa.String(40), nullable=False),
        sa.Column("fundamento", sa.String(120), nullable=False),
        sa.Column("validada", sa.Boolean, nullable=False, server_default=sa.false()),
        *_ts(),
        sa.UniqueConstraint("ministerio", "tipo", name="uq_ext_at_eje_regla"),
    )

    op.create_table(
        "ext_at_sync_log",
        _id(),
        sa.Column("modo", sa.String(20), nullable=False),
        sa.Column("iniciado_en", _TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("terminado_en", _TZ),
        sa.Column("estado", sa.String(10), nullable=False, server_default="en_curso"),
        *[sa.Column(c, sa.Integer, nullable=False, server_default="0") for c in (
            "acciones_leidas", "anuncios_leidos", "nuevas", "actualizadas", "sin_cambios",
            "dadas_de_baja", "reactivadas", "sin_vincular", "sin_eje", "pedidos", "reintentos_429",
        )],
        sa.Column("acciones_total_origen", sa.Integer),
        sa.Column("resumen", sa.JSON),
        sa.Column("error", sa.Text),
        sa.Column("disparado_por", sa.String(100)),
    )

    op.create_table(
        "ext_at_accion",
        _id(),
        sa.Column("clave_identidad", sa.String(64), nullable=False),
        sa.Column("ocurrencia", sa.SmallInteger, nullable=False, server_default="1"),
        sa.Column("hash_contenido", sa.String(64), nullable=False),
        sa.Column("fecha", sa.Date, index=True),
        sa.Column("fecha_texto", sa.String(30)),
        sa.Column("anio", sa.SmallInteger, index=True),
        sa.Column("departamento_origen", sa.String(100), nullable=False),
        sa.Column("localidad_origen", sa.String(150), nullable=False),
        sa.Column("nivel_territorial", sa.String(15), nullable=False),
        sa.Column("id_geo", sa.String(20), index=True),
        sa.Column("codigo_indec", sa.String(20), index=True),
        sa.Column("departamento", sa.String(100), index=True),
        sa.Column("ministerio", sa.String(80), nullable=False, index=True),
        sa.Column("tipo", sa.String(150)),
        sa.Column("accion", sa.String(400)),
        sa.Column("detalle", sa.Text),
        sa.Column("comentarios", sa.Text),
        sa.Column("estado", sa.String(20), nullable=False),
        sa.Column("monto", _MONTO),
        sa.Column("moneda", sa.String(3), nullable=False, server_default="ARS"),
        sa.Column("avance", sa.Numeric(5, 4)),
        sa.Column("autorizada", sa.String(40)),
        sa.Column("tipologia", sa.String(30)),
        sa.Column("fecha_inicio", sa.Date),
        sa.Column("fecha_fin", sa.Date),
        sa.Column("relacion", sa.String(15), nullable=False, server_default="nuevo", index=True),
        sa.Column("vinculo_tabla", sa.String(60)),
        sa.Column("vinculo_clave", sa.String(120)),
        sa.Column("eje", sa.String(40), index=True),
        sa.Column("eje_regla_id", sa.Integer, sa.ForeignKey("ext_at_eje_regla.id")),
        *_vistas(),
        *_ts(),
        sa.UniqueConstraint("clave_identidad", "ocurrencia", name="uq_ext_at_accion_clave"),
    )

    op.create_table(
        "ext_at_accion_estado_hist",
        _id(),
        sa.Column("accion_id", sa.Integer, sa.ForeignKey("ext_at_accion.id"), nullable=False, index=True),
        sa.Column("estado_anterior", sa.String(20)),
        sa.Column("estado_nuevo", sa.String(20)),
        sa.Column("avance_anterior", sa.Numeric(5, 4)),
        sa.Column("avance_nuevo", sa.Numeric(5, 4)),
        sa.Column("sync_log_id", sa.Integer, sa.ForeignKey("ext_at_sync_log.id")),
        sa.Column("detectado_en", _TZ, nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "ext_at_anuncio",
        _id(),
        sa.Column("id_origen", sa.Integer, nullable=False),
        sa.Column("hash_contenido", sa.String(64), nullable=False),
        sa.Column("fecha", sa.Date, index=True),
        sa.Column("anio", sa.SmallInteger),
        sa.Column("ambito", sa.String(20)),
        sa.Column("alcance", sa.String(20)),
        sa.Column("eje", sa.String(40), index=True),
        sa.Column("ministerio", sa.String(80), index=True),
        sa.Column("anuncio", sa.Text),
        sa.Column("detalle", sa.Text),
        sa.Column("estado", sa.String(20)),
        sa.Column("estado_desagregado", sa.String(40)),
        sa.Column("fuentes_anuncio", sa.JSON),
        sa.Column("fuentes_seguimiento", sa.JSON),
        sa.Column("relacion", sa.String(15), nullable=False, server_default="nuevo", index=True),
        sa.Column("vinculo_tabla", sa.String(60)),
        sa.Column("vinculo_clave", sa.String(120)),
        *_vistas(),
        *_ts(),
        sa.UniqueConstraint("id_origen", name="uq_ext_at_anuncio_id_origen"),
    )

    op.create_table(
        "ext_at_anuncio_territorio",
        _id(),
        sa.Column("id_origen", sa.Integer, nullable=False, index=True),
        sa.Column("nivel_territorial", sa.String(15), nullable=False),
        sa.Column("clave_territorio", sa.String(200), nullable=False),
        sa.Column("departamento", sa.String(100), index=True),
        sa.Column("id_geo", sa.String(20), index=True),
        sa.Column("codigo_indec", sa.String(20), index=True),
        *_ts(),
        sa.UniqueConstraint("id_origen", "nivel_territorial", "clave_territorio", name="uq_ext_at_anuncio_territorio"),
    )

    ahora = datetime.now(timezone.utc)
    op.bulk_insert(reglas, [
        {"ministerio": m, "tipo": t, "eje": e, "fundamento": f, "validada": True,
         "created_at": ahora, "updated_at": ahora}
        for m, t, e, f in REGLAS_SEMILLA
    ])


def downgrade() -> None:
    for t in ("ext_at_anuncio_territorio", "ext_at_anuncio", "ext_at_accion_estado_hist", "ext_at_accion",
              "ext_at_sync_log", "ext_at_eje_regla"):
        op.drop_table(t)
