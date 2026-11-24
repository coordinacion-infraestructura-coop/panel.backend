"""Normalización de filas del sitio Acciones en Territorio (spec §1.3, §4.2). Sin base de datos.

Las filas del sitio omiten las columnas vacías, así que todo se lee con `.get()`.
"""
import hashlib
import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

TODO_EL_DEPARTAMENTO = "todo el departamento"

# Campos de identidad (qué acción es) y campos que pueden cambiar (spec §4.2).
CAMPOS_IDENTIDAD = (
    "Localidad_Departamento", "Ministerio", "Tipo", "Acción", "Detalle de la acción",
    "Fecha", "Monto Inversión", "Moneda",
)
CAMPOS_MUTABLES = ("Estado", "Comentarios", "AVANCE", "AUTORIZADA", "FECHA FIN", "TIPOLOGÍA")


def texto_norm(s: Any) -> str:
    """Minúsculas, sin tildes, sin puntuación, espacios colapsados. Para comparar."""
    if s is None:
        return ""
    s = "".join(c for c in unicodedata.normalize("NFKD", str(s)) if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9 ]", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def limpio(s: Any) -> str | None:
    """Texto recortado; vacío, '-' o 'None' → None."""
    if s is None:
        return None
    t = str(s).strip()
    return None if t in ("", "-", "None") else t


def corte(v: Any, n: int) -> str | None:
    """`limpio()` recortado a `n` caracteres."""
    t = limpio(v)
    return t[:n] if t else None


def parse_fecha(v: Any) -> tuple[date | None, int | None]:
    """`AAAA-MM-DD[ HH:MM:SS]`, `DD/MM/AAAA` o `AAAA` suelto → (fecha, año)."""
    t = limpio(v)
    if not t:
        return None, None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        try:
            d = date(int(m[1]), int(m[2]), int(m[3]))
            return d, d.year
        except ValueError:
            return None, None
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", t)
    if m:
        try:
            d = date(int(m[3]), int(m[2]), int(m[1]))
            return d, d.year
        except ValueError:
            return None, None
    m = re.match(r"^(\d{4})$", t)
    if m and 2000 <= int(m[1]) <= 2100:
        return None, int(m[1])
    return None, None


def parse_monto(v: Any) -> Decimal | None:
    """`$2.062.082`, `$1.234,56`, `US$ 15.000` → Decimal. Punto = miles, coma = decimales."""
    t = limpio(v)
    if not t:
        return None
    t = re.sub(r"[^\d,.\-]", "", t)
    if not t:
        return None
    t = t.replace(".", "").replace(",", ".") if "," in t else t.replace(".", "")
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


def parse_avance(v: Any) -> Decimal | None:
    """`97%` → 0.97; `0.97` → 0.97; `100` → 1."""
    t = limpio(v)
    if not t:
        return None
    try:
        n = Decimal(t.replace("%", "").replace(",", ".").strip())
    except InvalidOperation:
        return None
    return (n / 100) if (n > 1 or "%" in t) else n


def _sha(partes: list[str]) -> str:
    return hashlib.sha256("\x1f".join(partes).encode("utf-8")).hexdigest()


def clave_identidad(fila: dict) -> str:
    partes = []
    for campo in CAMPOS_IDENTIDAD:
        v = fila.get(campo)
        if campo == "Fecha":
            d, anio = parse_fecha(v)
            partes.append(d.isoformat() if d else (str(anio) if anio else texto_norm(v)))
        elif campo == "Monto Inversión":
            m = parse_monto(v)
            partes.append(str(m.normalize()) if m is not None else "")
        else:
            partes.append(texto_norm(v))
    return _sha(partes)


def hash_contenido(fila: dict) -> str:
    return _sha([str(limpio(fila.get(c)) or "") for c in CAMPOS_MUTABLES])


def asignar_ocurrencias(filas: list[dict]) -> list[tuple[str, int, str, dict]]:
    """(clave, ocurrencia, hash, fila) para cada fila. Dentro de un grupo con la misma clave,
    la ocurrencia se asigna en orden de `hash_contenido` (y del texto completo como
    desempate) para que no dependa del orden en que el sitio devuelve las filas."""
    grupos: dict[str, list[tuple[str, dict]]] = {}
    for f in filas:
        grupos.setdefault(clave_identidad(f), []).append((hash_contenido(f), f))
    salida = []
    for clave, items in grupos.items():
        items.sort(key=lambda x: (x[0], repr(sorted((k, str(v)) for k, v in x[1].items()))))
        for i, (h, f) in enumerate(items, start=1):
            salida.append((clave, i, h, f))
    return salida


def separar_localidad(localidad_departamento: str) -> tuple[str, str]:
    """`"NOMBRE, DEPARTAMENTO"` → (nombre, departamento). Corta en la última coma."""
    nombre, _, dep = (localidad_departamento or "").rpartition(", ")
    return (nombre or localidad_departamento or "").strip(), dep.strip()


def fila_a_columnas(fila: dict) -> dict:
    """Columnas de `ext_at_accion` que salen directo de la fila (sin geo, relación ni eje)."""
    fecha, anio = parse_fecha(fila.get("Fecha"))
    ini, _ = parse_fecha(fila.get("FECHA INICIO"))
    fin, _ = parse_fecha(fila.get("FECHA FIN"))
    moneda = (limpio(fila.get("Moneda")) or "ARS").upper()
    return {
        "fecha": fecha,
        "fecha_texto": corte(fila.get("Fecha"), 30),
        "anio": anio,
        "departamento_origen": corte(fila.get("Departamento"), 100) or "",
        "localidad_origen": corte(fila.get("Localidad"), 150) or "",
        "ministerio": corte(fila.get("Ministerio"), 80) or "SIN MINISTERIO",
        "tipo": corte(fila.get("Tipo"), 150),
        "accion": corte(fila.get("Acción"), 400),
        "detalle": limpio(fila.get("Detalle de la acción")),
        "comentarios": limpio(fila.get("Comentarios")),
        "estado": corte(fila.get("Estado"), 20) or "SIN ESTADO",
        "monto": parse_monto(fila.get("Monto Inversión")),
        "moneda": "USD" if moneda.startswith("US") else moneda[:3],
        "avance": parse_avance(fila.get("AVANCE")),
        "autorizada": corte(fila.get("AUTORIZADA"), 40),
        "tipologia": corte(fila.get("TIPOLOGÍA"), 30),
        "fecha_inicio": ini,
        "fecha_fin": fin,
    }


def departamento_clave(dep: Any) -> str | None:
    """Departamento comparable entre fuentes: `Río Cuarto`, `RIO CUARTO` → `RIO CUARTO`."""
    return texto_norm(dep).upper() or None


def es_departamental(localidad: str | None) -> bool:
    return texto_norm(localidad).startswith(TODO_EL_DEPARTAMENTO)


def anuncio_a_columnas(a: dict) -> dict:
    fecha, anio = parse_fecha(a.get("fecha"))
    return {
        "fecha": fecha,
        "anio": a.get("anio") if isinstance(a.get("anio"), int) else anio,
        "ambito": corte(a.get("ambito"), 20),
        "alcance": corte(a.get("alcance"), 20),
        "eje": corte(a.get("eje"), 40),
        "ministerio": corte(a.get("ministerio"), 80),
        "anuncio": limpio(a.get("anuncio")),
        "detalle": limpio(a.get("detalle")),
        "estado": corte(a.get("estado"), 20),
        "estado_desagregado": corte(a.get("estadoDesagregado"), 40),
        "fuentes_anuncio": a.get("fuentesAnuncio") or None,
        "fuentes_seguimiento": a.get("fuentesSeguimiento") or None,
    }


def hash_anuncio(a: dict) -> str:
    return _sha([repr(a.get(k)) for k in sorted(a)])

