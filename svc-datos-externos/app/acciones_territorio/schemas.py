"""Respuestas del Tablero para Acciones en Territorio (spec §7)."""
from datetime import date, datetime

from pydantic import BaseModel


class MontoMoneda(BaseModel):
    moneda: str
    monto: float
    cantidad_con_monto: int


class ConteoMontos(BaseModel):
    clave: str | None
    cantidad: int
    montos: list[MontoMoneda]


class Conteo(BaseModel):
    clave: str | None
    cantidad: int


class ResumenAcciones(BaseModel):
    cantidad: int
    # "posible duplicado": se cuentan aparte y no suman (spec §5.2).
    a_revisar: int
    montos: list[MontoMoneda]  # ARS y USD separados, nunca sumados
    por_estado: list[Conteo]
    por_eje: list[ConteoMontos]
    por_ministerio: list[ConteoMontos]
    por_anio: list[Conteo]


class ResumenAnuncios(BaseModel):
    cantidad: int
    por_estado: list[Conteo]
    por_eje: list[Conteo]
    por_ministerio: list[Conteo]


class ResumenAccionesTerritorio(BaseModel):
    acciones: ResumenAcciones
    anuncios: ResumenAnuncios
    actualizado: datetime | None


class AccionFila(BaseModel):
    id: int
    fecha: date | None
    anio: int | None
    departamento: str | None
    localidad: str
    nivel_territorial: str
    codigo_indec: str | None
    ministerio: str
    tipo: str | None
    accion: str | None
    detalle: str | None
    comentarios: str | None
    estado: str
    monto: float | None
    moneda: str
    avance: float | None
    relacion: str
    eje: str | None


class AccionesLista(BaseModel):
    items: list[AccionFila]
    total: int


class AnuncioFila(BaseModel):
    id_origen: int
    fecha: date | None
    anio: int | None
    ministerio: str | None
    anuncio: str | None
    detalle: str | None
    estado: str | None
    estado_desagregado: str | None
    eje: str | None
    alcance: str | None
    ambito: str | None
    fuentes: list[str]
    # "gobierno" = también está en la planilla "Gobierno" de la Privada (ext_gob_anuncio).
    fuente: str


class AnunciosLista(BaseModel):
    items: list[AnuncioFila]
    total: int
