"""Vínculo de cada acción del sitio con lo que ya tenemos (spec §5). Sin base de datos.

Reglas validadas en el cruce fila por fila del 2026-11-24 (spec §2). El vínculo guarda una
clave natural del registro nuestro, porque esas tablas se reemplazan en cada corrida.
Un registro nuestro queda vinculado como mucho a una fila del sitio.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher

from app.acciones_territorio.normalizar import texto_norm

YA = "ya_lo_tenemos"
COMPLEMENTA = "complementa"
NUEVO = "nuevo"
REVISAR = "revisar"

SIMILITUD_MIN = 0.85
LARGO_MIN_CONTENIDO = 12  # para "nombre contenido en una obra de otra localidad"
TOLERANCIA_MONTO = Decimal("1")


@dataclass
class Referencias:
    """Lo nuestro, ya leído de la base. Claves territoriales: INDEC para las planillas de
    Gobierno, `id_geo` para Gasífera."""

    # codigo_indec -> [(id_obra, nombre_norm)]
    obras: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    # codigo_indec -> [(clave, monto)]
    focom: dict[str, list[tuple[str, Decimal | None]]] = field(default_factory=dict)
    # codigo_indec -> [(clave, monto, fecha)]
    prestamos: dict[str, list[tuple[str, Decimal | None, date | None]]] = field(default_factory=dict)
    # id_geo -> [(id, accion_norm)]; None = no se pudo leer Gasífera (fail-closed → revisar)
    gas: dict[str, list[tuple[str, str]]] | None = field(default_factory=dict)
    ascasu: set[int] = field(default_factory=set)

    def __post_init__(self) -> None:
        self._todas_las_obras = None

    def todas_las_obras(self) -> list[tuple[str, str, str]]:
        if self._todas_las_obras is None:
            self._todas_las_obras = [(indec, id_obra, n) for indec, obras in self.obras.items() for id_obra, n in obras]
        return self._todas_las_obras


@dataclass
class Resultado:
    relacion: str
    vinculo_tabla: str | None = None
    vinculo_clave: str | None = None


def _sim(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _parecido(a: str, b: str) -> bool:
    return bool(a) and bool(b) and (_sim(a, b) >= SIMILITUD_MIN or a in b or b in a)


def _monto_igual(a: Decimal | None, b: Decimal | None) -> bool:
    return a is not None and b is not None and abs(Decimal(a) - Decimal(b)) <= TOLERANCIA_MONTO


class Vinculador:
    def __init__(self, ref: Referencias):
        self.ref = ref
        self.usados: set[tuple[str, str]] = set()

    def _tomar(self, tabla: str, clave: str) -> Resultado:
        self.usados.add((tabla, clave))
        return Resultado(YA, tabla, clave)

    def _libre(self, tabla: str, clave: str) -> bool:
        return (tabla, clave) not in self.usados

    def vincular(self, a: dict) -> Resultado:
        """`a`: columnas de `ext_at_accion` (ministerio, accion, tipologia, monto, fecha,
        codigo_indec, id_geo)."""
        ministerio = texto_norm(a.get("ministerio"))
        accion = texto_norm(a.get("accion"))
        indec = a.get("codigo_indec")

        if ministerio == "infraestructura":
            if texto_norm(a.get("tipologia")) != "obra":
                return Resultado(NUEVO)
            return self._obra(accion, indec)

        if ministerio == "gobierno" and accion == "focom":
            for clave, monto in self.ref.focom.get(indec or "", []):
                if self._libre("ext_gob_focom", clave) and _monto_igual(monto, a.get("monto")):
                    return self._tomar("ext_gob_focom", clave)
            return Resultado(REVISAR)

        if ministerio == "gobierno" and accion == "fondo permanente":
            candidatos = [
                (clave, fecha) for clave, monto, fecha in self.ref.prestamos.get(indec or "", [])
                if self._libre("ext_gob_fperm_prestamo", clave) and _monto_igual(monto, a.get("monto"))
            ]
            if candidatos:
                candidatos.sort(key=lambda c: c[1] != a.get("fecha"))  # misma fecha primero
                return self._tomar("ext_gob_fperm_prestamo", candidatos[0][0])
            # Entrega fechada: nosotros solo tenemos el cupo por etapa (spec §2).
            return Resultado(COMPLEMENTA, "ext_gob_fperm_etapa", indec)

        if ministerio == "cooperativas y mutuales":
            if accion == "ayuda economica no reembolsable":
                return Resultado(NUEVO)
            if self.ref.gas is None:
                return Resultado(REVISAR)
            for gid, g_accion in self.ref.gas.get(a.get("id_geo") or "", []):
                if self._libre("gas_pit_acciones_territorio", gid) and _sim(accion, g_accion) >= SIMILITUD_MIN:
                    return self._tomar("gas_pit_acciones_territorio", gid)
            return Resultado(REVISAR)

        return Resultado(NUEVO)

    def _obra(self, accion: str, indec: str | None) -> Resultado:
        if not accion:
            return Resultado(REVISAR)
        for id_obra, nombre in self.ref.obras.get(indec or "", []):
            clave = f"{id_obra}|{indec}"
            if self._libre("ext_gob_obra", clave) and _parecido(accion, nombre):
                return self._tomar("ext_gob_obra", clave)
        # Obra compartida entre localidades: el sitio la lista en una localidad que nuestra
        # planilla no tiene, o con otro nombre de tramo.
        for o_indec, id_obra, nombre in self.ref.todas_las_obras():
            if len(nombre) > LARGO_MIN_CONTENIDO and len(accion) > LARGO_MIN_CONTENIDO and (accion in nombre or nombre in accion):
                return Resultado(YA, "ext_gob_obra", f"{id_obra}|{o_indec}")
        return Resultado(REVISAR)

    def vincular_anuncio(self, id_origen: int) -> Resultado:
        if id_origen in self.ref.ascasu:
            return Resultado(YA, "ext_gob_anuncio", str(id_origen))
        return Resultado(NUEVO)
