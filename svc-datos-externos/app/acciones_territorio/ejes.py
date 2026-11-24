"""Eje de gobierno de cada acción (spec §6.2).

Las reglas viven en `ext_at_eje_regla` (las siembra la migración 0012 desde
`REGLAS_SEMILLA`). Se aplica primero la regla de (ministerio, tipo) y si no hay, la del
ministerio. Ministerio o tipo sin regla → eje NULL (se cuenta en el log).
"""
from app.acciones_territorio.normalizar import texto_norm

PRODUCTIVA = "PRODUCTIVA Y DESARROLLISTA"
INCLUSIVA = "INCLUSIVA Y SOSTENIBLE"
ACCESIBLE = "ACCESIBLE E INTEGRADA"
SEGURA = "SEGURA Y PROTEGIDA"
FEDERAL = "FEDERAL E INNOVADORA"
EJES = (PRODUCTIVA, INCLUSIVA, ACCESIBLE, SEGURA, FEDERAL)

# (ministerio, tipo | None, eje, fundamento). Aprobadas por el usuario el 2026-11-24 (spec 1.0.0).
REGLAS_SEMILLA: list[tuple[str, str | None, str, str]] = [
    ("GOBIERNO", None, PRODUCTIVA, "anuncios 89 %"),
    ("EDUCACION", None, ACCESIBLE, "anuncios 94 %"),
    ("BIOAGROINDUSTRIA", None, PRODUCTIVA, "anuncios 92 %"),
    ("ECONOMIA Y FINANZAS", None, PRODUCTIVA, "anuncios 62 %"),
    ("ECONOMIA Y FINANZAS", "INTENERNET - CONEXIÓN SATELITAL", FEDERAL, "propuesta"),
    ("ECONOMIA Y FINANZAS", "CIDI", FEDERAL, "propuesta"),
    ("DESARROLLO SOCIAL", None, INCLUSIVA, "anuncios 74 %"),
    ("SALUD", None, ACCESIBLE, "anuncios 98 %"),
    ("INFRAESTRUCTURA", None, PRODUCTIVA, "anuncios 92 %"),
    ("INFRAESTRUCTURA", "ENERGÍA", INCLUSIVA, "propuesta"),
    ("PRODUCCION", None, PRODUCTIVA, "anuncios 95 %"),
    ("VINCULACION COMUNITARIA", None, INCLUSIVA, "anuncios 80 %"),
    ("SECRETARIA GENERAL DE LA GOBERNACION", "BOLETO EDUCATIVO CORDOBES", ACCESIBLE, "propuesta"),
    ("SECRETARIA GENERAL DE LA GOBERNACION", "PAICOR", INCLUSIVA, "propuesta"),
    ("COOPERATIVAS Y MUTUALES", None, PRODUCTIVA, "anuncios 94 %"),
    ("AGENCIA CORDOBA DEPORTES", None, INCLUSIVA, "anuncios 91 %"),
    ("SEGURIDAD", None, SEGURA, "anuncios 98 %"),
    ("AGENCIA CORDOBA JOVEN", None, INCLUSIVA, "propuesta"),
    ("HABITAT Y DES. EMPRENDEDOR", None, INCLUSIVA, "anuncios 94 %"),
    ("PROCORDOBA", None, PRODUCTIVA, "anuncios 100 %"),
    ("AMBIENTE", None, INCLUSIVA, "anuncios 100 %"),
    ("JUSTICIA Y TRABAJO", None, SEGURA, "anuncios 100 %"),
    ("AGENCIA CORDOBA TURISMO", None, PRODUCTIVA, "anuncios 67 %"),
    ("APROSS", None, ACCESIBLE, "propuesta"),
    ("UPC", None, ACCESIBLE, "anuncios 88 %"),
]


class AsignadorEje:
    """Índice en memoria de las reglas: `(min_norm, tipo_norm | "") -> (regla_id, eje)`."""

    def __init__(self, reglas: list[tuple[int, str, str | None, str]]):
        self._idx = {(texto_norm(m), texto_norm(t) if t else ""): (rid, eje) for rid, m, t, eje in reglas}

    def asignar(self, ministerio: str | None, tipo: str | None) -> tuple[int | None, str | None]:
        m = texto_norm(ministerio)
        return self._idx.get((m, texto_norm(tipo))) or self._idx.get((m, "")) or (None, None)
