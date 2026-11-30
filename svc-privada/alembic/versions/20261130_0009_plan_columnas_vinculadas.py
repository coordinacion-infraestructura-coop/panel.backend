"""priv_plan_columnas: columnas vinculadas al panel del programa

docs/files/spec-privada-planificacion-programas.md §14 (1.8.0). Tipo de columna `vinculada` con
`campo_fuente` (un campo del catálogo cerrado de la fuente del programa). Su valor no se guarda:
se calcula en cada lectura desde el panel.

Además, en los programas con fuente `cordoba_hogar`, «Viviendas» y «¿Convenio?» dejan de ser
columnas fijas de la pantalla y pasan a ser columnas vinculadas creadas acá (decisión del usuario
del 2026-11-30), para que se puedan ocultar, renombrar y reordenar como las demás.

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-30 00:00:00.000000
"""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

VINCULADAS_CH = [("Viviendas", "viviendas", "cantidad_viviendas"), ("¿Convenio?", "convenio", "convenio")]


def upgrade() -> None:
    op.add_column("priv_plan_columnas", sa.Column("campo_fuente", sa.String(60), nullable=True))

    conn = op.get_bind()
    ahora = datetime.now(timezone.utc)
    programas = conn.execute(sa.text(
        "SELECT id FROM priv_plan_programas WHERE fuente = 'cordoba_hogar' AND deleted_at IS NULL"
    )).scalars().all()
    for pid in programas:
        claves = set(conn.execute(sa.text(
            "SELECT clave FROM priv_plan_columnas WHERE programa_id = :p"), {"p": pid}).scalars())
        orden = conn.execute(sa.text(
            "SELECT COALESCE(MAX(orden), 0) FROM priv_plan_columnas WHERE programa_id = :p AND deleted_at IS NULL"
        ), {"p": pid}).scalar_one()
        for nombre, base, campo in VINCULADAS_CH:
            clave, n = base, 2
            while clave in claves:
                clave, n = f"{base}_{n}", n + 1
            claves.add(clave)
            orden += 1
            conn.execute(sa.text(
                "INSERT INTO priv_plan_columnas (programa_id, clave, nombre, tipo, campo_fuente, orden, visible,"
                " created_at, created_by, updated_at, updated_by)"
                " VALUES (:p, :clave, :nombre, 'vinculada', :campo, :orden, true, :ahora, 'migracion-0009', :ahora, 'migracion-0009')"
            ), {"p": pid, "clave": clave, "nombre": nombre, "campo": campo, "orden": orden, "ahora": ahora})


def downgrade() -> None:
    op.execute("DELETE FROM priv_plan_columnas WHERE tipo = 'vinculada'")
    op.drop_column("priv_plan_columnas", "campo_fuente")
