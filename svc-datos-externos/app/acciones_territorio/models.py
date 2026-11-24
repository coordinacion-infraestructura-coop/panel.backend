"""Acciones en Territorio: espejo de solo lectura del tablero provincial
`acciones-territorio.vercel.app` (spec-datos-externos-acciones-territorio.md §3, ADR-037).

A diferencia de los espejos de planillas (que se reemplazan completos), acá cada fila
se conserva: alta, actualización en el lugar, baja lógica (`deleted_at`) y reactivación.
Las acciones no traen id en el origen: se identifican por `clave_identidad` +
`ocurrencia` (§4.2). Los anuncios sí: `id_origen`.

Los vínculos con nuestras fuentes guardan una **clave natural** (`vinculo_clave`), no el
`id` de la otra tabla: esas tablas se reemplazan en cada corrida y su `id` cambia.
"""
from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.gob_transferencias.models import _now, _Timestamps

_MONTO = Numeric(18, 2)


class ExtAtEjeRegla(_Timestamps, Base):
    """Regla de eje de gobierno por ministerio y, opcionalmente, tipo (spec §6.2)."""

    __tablename__ = "ext_at_eje_regla"
    __table_args__ = (UniqueConstraint("ministerio", "tipo", name="uq_ext_at_eje_regla"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ministerio: Mapped[str] = mapped_column(String(80), nullable=False)
    # NULL = vale para todo el ministerio.
    tipo: Mapped[str | None] = mapped_column(String(150))
    eje: Mapped[str] = mapped_column(String(40), nullable=False)
    # "anuncios NN %" (sale de los anuncios del propio ministerio) o "propuesta".
    fundamento: Mapped[str] = mapped_column(String(120), nullable=False)
    validada: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ExtAtAccion(_Timestamps, Base):
    __tablename__ = "ext_at_accion"
    __table_args__ = (UniqueConstraint("clave_identidad", "ocurrencia", name="uq_ext_at_accion_clave"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clave_identidad: Mapped[str] = mapped_column(String(64), nullable=False)
    ocurrencia: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    hash_contenido: Mapped[str] = mapped_column(String(64), nullable=False)

    fecha: Mapped[date | None] = mapped_column(Date, index=True)
    fecha_texto: Mapped[str | None] = mapped_column(String(30))
    anio: Mapped[int | None] = mapped_column(SmallInteger, index=True)

    departamento_origen: Mapped[str] = mapped_column(String(100), nullable=False)
    localidad_origen: Mapped[str] = mapped_column(String(150), nullable=False)
    # localidad | departamento | provincia | sin_vincular
    nivel_territorial: Mapped[str] = mapped_column(String(15), nullable=False)
    id_geo: Mapped[str | None] = mapped_column(String(20), index=True)
    codigo_indec: Mapped[str | None] = mapped_column(String(20), index=True)
    departamento: Mapped[str | None] = mapped_column(String(100), index=True)

    ministerio: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    tipo: Mapped[str | None] = mapped_column(String(150))
    accion: Mapped[str | None] = mapped_column(String(400))
    detalle: Mapped[str | None] = mapped_column(Text)
    comentarios: Mapped[str | None] = mapped_column(Text)
    estado: Mapped[str] = mapped_column(String(20), nullable=False)
    monto: Mapped[float | None] = mapped_column(_MONTO)
    moneda: Mapped[str] = mapped_column(String(3), nullable=False, default="ARS")
    avance: Mapped[float | None] = mapped_column(Numeric(5, 4))
    autorizada: Mapped[str | None] = mapped_column(String(40))
    tipologia: Mapped[str | None] = mapped_column(String(30))
    fecha_inicio: Mapped[date | None] = mapped_column(Date)
    fecha_fin: Mapped[date | None] = mapped_column(Date)

    # ya_lo_tenemos | complementa | nuevo | revisar (spec §5, §6.1)
    relacion: Mapped[str] = mapped_column(String(15), nullable=False, default="nuevo", index=True)
    vinculo_tabla: Mapped[str | None] = mapped_column(String(60))
    vinculo_clave: Mapped[str | None] = mapped_column(String(120))
    eje: Mapped[str | None] = mapped_column(String(40), index=True)
    eje_regla_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("ext_at_eje_regla.id"))

    primera_vez: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    ultima_vez: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExtAtAccionEstadoHist(Base):
    __tablename__ = "ext_at_accion_estado_hist"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    accion_id: Mapped[int] = mapped_column(Integer, ForeignKey("ext_at_accion.id"), nullable=False, index=True)
    estado_anterior: Mapped[str | None] = mapped_column(String(20))
    estado_nuevo: Mapped[str | None] = mapped_column(String(20))
    avance_anterior: Mapped[float | None] = mapped_column(Numeric(5, 4))
    avance_nuevo: Mapped[float | None] = mapped_column(Numeric(5, 4))
    sync_log_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("ext_at_sync_log.id"))
    detectado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class ExtAtAnuncio(_Timestamps, Base):
    """Todos los anuncios del sitio. Los de Gobierno quedan `ya_lo_tenemos` vinculados a
    `ext_gob_anuncio.ascasu`: se muestra el registro nuestro y de acá se toman eje, alcance
    y ámbito (spec §2, §4.5)."""

    __tablename__ = "ext_at_anuncio"
    __table_args__ = (UniqueConstraint("id_origen", name="uq_ext_at_anuncio_id_origen"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id_origen: Mapped[int] = mapped_column(Integer, nullable=False)
    hash_contenido: Mapped[str] = mapped_column(String(64), nullable=False)
    fecha: Mapped[date | None] = mapped_column(Date, index=True)
    anio: Mapped[int | None] = mapped_column(SmallInteger)
    ambito: Mapped[str | None] = mapped_column(String(20))
    alcance: Mapped[str | None] = mapped_column(String(20))
    eje: Mapped[str | None] = mapped_column(String(40), index=True)
    ministerio: Mapped[str | None] = mapped_column(String(80), index=True)
    anuncio: Mapped[str | None] = mapped_column(Text)
    detalle: Mapped[str | None] = mapped_column(Text)
    estado: Mapped[str | None] = mapped_column(String(20))
    estado_desagregado: Mapped[str | None] = mapped_column(String(40))
    fuentes_anuncio: Mapped[list | None] = mapped_column(JSON)
    fuentes_seguimiento: Mapped[list | None] = mapped_column(JSON)
    relacion: Mapped[str] = mapped_column(String(15), nullable=False, default="nuevo", index=True)
    vinculo_tabla: Mapped[str | None] = mapped_column(String(60))
    vinculo_clave: Mapped[str | None] = mapped_column(String(120))
    primera_vez: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    ultima_vez: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExtAtAnuncioTerritorio(_Timestamps, Base):
    """Territorio de cada anuncio, obtenido filtrando el sitio por departamento o por
    localidad (la fila no lo trae, spec §4.5). Se reemplaza por nivel en cada pasada."""

    __tablename__ = "ext_at_anuncio_territorio"
    __table_args__ = (
        UniqueConstraint("id_origen", "nivel_territorial", "clave_territorio", name="uq_ext_at_anuncio_territorio"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id_origen: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    nivel_territorial: Mapped[str] = mapped_column(String(15), nullable=False)
    # Departamento o "LOCALIDAD, DEPARTAMENTO" tal como lo usa el sitio.
    clave_territorio: Mapped[str] = mapped_column(String(200), nullable=False)
    departamento: Mapped[str | None] = mapped_column(String(100), index=True)
    id_geo: Mapped[str | None] = mapped_column(String(20), index=True)
    codigo_indec: Mapped[str | None] = mapped_column(String(20), index=True)


class ExtAtSyncLog(Base):
    __tablename__ = "ext_at_sync_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    modo: Mapped[str] = mapped_column(String(20), nullable=False)  # diario | territorio_localidad
    iniciado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    terminado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    estado: Mapped[str] = mapped_column(String(10), nullable=False, default="en_curso")  # en_curso|ok|parcial|error
    acciones_leidas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    acciones_total_origen: Mapped[int | None] = mapped_column(Integer)
    anuncios_leidos: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    nuevas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    actualizadas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sin_cambios: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dadas_de_baja: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reactivadas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sin_vincular: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sin_eje: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pedidos: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reintentos_429: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Conteos por relación y avisos (diferencias de conteo, freno del 90 %, fuente caída).
    resumen: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    disparado_por: Mapped[str | None] = mapped_column(String(100))
