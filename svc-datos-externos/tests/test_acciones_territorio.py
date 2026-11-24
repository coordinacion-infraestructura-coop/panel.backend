"""Acciones en Territorio (docs/files/spec-datos-externos-acciones-territorio.md, ADR-037).

El sitio se simula con `httpx.MockTransport`; el resolvedor de svc-vivienda y la lectura de
Gasífera se reemplazan por funciones fijas. Nunca se llama al sitio real."""
import json
import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from app.acciones_territorio import normalizar as nz
from app.acciones_territorio import sync as at_sync
from app.acciones_territorio.cliente import ClienteAccionesTerritorio, FuenteError
from app.acciones_territorio.ejes import REGLAS_SEMILLA, AsignadorEje
from app.acciones_territorio.models import (
    ExtAtAccion,
    ExtAtAccionEstadoHist,
    ExtAtAnuncio,
    ExtAtAnuncioTerritorio,
    ExtAtEjeRegla,
    ExtAtSyncLog,
)
from app.acciones_territorio.vinculo import COMPLEMENTA, NUEVO, REVISAR, YA, Referencias, Vinculador
from app.config import settings
from app.gob_fondos.models import ExtGobFpermPrestamo
from app.gob_gestion.models import ExtGobObra
from app.gob_privada.models import ExtGobAnuncio, ExtGobFocom
from app.gobierno.models import ExtGobLocalidad

# ── normalizar ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("v,esperado", [
    ("2024-01-09 00:00:00", (date(2024, 1, 9), 2024)),
    ("09/01/2024", (date(2024, 1, 9), 2024)),
    ("2025", (None, 2025)),
    (None, (None, None)),
    ("31/02/2024", (None, None)),
    ("cualquier cosa", (None, None)),
])
def test_parse_fecha_tres_formatos(v, esperado):
    assert nz.parse_fecha(v) == esperado


@pytest.mark.parametrize("v,esperado", [
    ("$2.062.082", Decimal("2062082")),
    ("$1.234,56", Decimal("1234.56")),
    ("US$ 15.000", Decimal("15000")),
    ("", None),
    (None, None),
])
def test_parse_monto(v, esperado):
    assert nz.parse_monto(v) == esperado


def test_parse_avance():
    assert nz.parse_avance("97%") == Decimal("0.97")
    assert nz.parse_avance("100%") == Decimal("1")
    assert nz.parse_avance("0.5") == Decimal("0.5")
    assert nz.parse_avance(None) is None


def _fila(**kw) -> dict:
    base = {
        "Fecha": "09/01/2024", "Departamento": "SAN JUSTO", "Localidad": "BRINKMANN",
        "Localidad_Departamento": "BRINKMANN, SAN JUSTO", "Ministerio": "EDUCACION",
        "Tipo": "TECNOPRESENTE", "Acción": "ENTREGA DE EQUIPOS", "Estado": "CUMPLIDO",
        "Monto Inversión": "$1.000", "Moneda": "ARS",
    }
    base.update(kw)
    return {k: v for k, v in base.items() if v is not None}


def test_clave_no_depende_de_estado_ni_comentarios_ni_formato_de_fecha():
    a = _fila()
    b = _fila(Estado="EN EJECUCIÓN", Comentarios="algo", Fecha="2024-01-09 00:00:00")
    assert nz.clave_identidad(a) == nz.clave_identidad(b)
    assert nz.hash_contenido(a) != nz.hash_contenido(b)
    assert nz.clave_identidad(a) != nz.clave_identidad(_fila(**{"Monto Inversión": "$2.000"}))


def test_ocurrencias_estables_ante_cambio_de_orden():
    filas = [_fila(), _fila(), _fila(Comentarios="x"), _fila(Acción="OTRA")]
    a = {(c, o): h for c, o, h, _ in nz.asignar_ocurrencias(filas)}
    random.Random(3).shuffle(filas)
    b = {(c, o): h for c, o, h, _ in nz.asignar_ocurrencias(filas)}
    assert a == b
    assert len(a) == 4
    assert max(o for _, o in a) == 3


def test_fila_tolera_columnas_ausentes():
    cols = nz.fila_a_columnas({"Departamento": "MINAS", "Localidad": "X", "Ministerio": "SALUD", "Estado": "PENDIENTE"})
    assert cols["monto"] is None and cols["tipo"] is None and cols["moneda"] == "ARS"


def test_moneda_usd():
    assert nz.fila_a_columnas(_fila(Moneda="USD"))["moneda"] == "USD"


# ── ejes ─────────────────────────────────────────────────────────────────────


def test_eje_regla_de_tipo_antes_que_la_del_ministerio():
    a = AsignadorEje([(i, m, t, e) for i, (m, t, e, _) in enumerate(REGLAS_SEMILLA, start=1)])
    _, eje_tipo = a.asignar("ECONOMIA Y FINANZAS", "CIDI")
    _, eje_min = a.asignar("Economía y Finanzas", "CAPACITACION")
    assert eje_tipo == "FEDERAL E INNOVADORA"
    assert eje_min == "PRODUCTIVA Y DESARROLLISTA"
    assert a.asignar("MINISTERIO NUEVO", None) == (None, None)


# ── vínculo ──────────────────────────────────────────────────────────────────


def _ref(**kw) -> Referencias:
    r = Referencias()
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def test_obra_misma_localidad_y_uno_a_uno():
    v = Vinculador(_ref(obras={"14014": [("O1", nz.texto_norm("CONSTRUCCION - AUTOVIA PUNILLA - TRAMO X"))]}))
    a = {"ministerio": "INFRAESTRUCTURA", "tipologia": "OBRA", "accion": "AUTOVIA PUNILLA", "codigo_indec": "14014"}
    r = v.vincular(a)
    assert (r.relacion, r.vinculo_tabla, r.vinculo_clave) == (YA, "ext_gob_obra", "O1|14014")
    # Misma obra listada en otra localidad: obra compartida, también "ya lo tenemos".
    r2 = v.vincular({**a, "codigo_indec": "99999"})
    assert r2.relacion == YA
    assert v.vincular({**a, "accion": "OBRA DESCONOCIDA SIN PAR", "codigo_indec": "14014"}).relacion == REVISAR


def test_infraestructura_que_no_es_obra_es_nueva():
    v = Vinculador(_ref())
    assert v.vincular({"ministerio": "INFRAESTRUCTURA", "tipologia": "ACCIÓN", "accion": "X"}).relacion == NUEVO


def test_focom_por_localidad_y_monto():
    v = Vinculador(_ref(focom={"1": [("F1|1", Decimal("25000000"))]}))
    base = {"ministerio": "GOBIERNO", "accion": "FOCOM", "codigo_indec": "1"}
    assert v.vincular({**base, "monto": Decimal("25000000")}).vinculo_clave == "F1|1"
    # El mismo FOCOM no se vincula dos veces.
    assert v.vincular({**base, "monto": Decimal("25000000")}).relacion == REVISAR


def test_fondo_permanente_prestamo_o_complementa():
    v = Vinculador(_ref(prestamos={"1": [("1|2025-01-01|5000000", Decimal("5000000"), date(2025, 1, 1))]}))
    base = {"ministerio": "GOBIERNO", "accion": "FONDO PERMANENTE", "codigo_indec": "1"}
    assert v.vincular({**base, "monto": Decimal("5000000")}).relacion == YA
    r = v.vincular({**base, "monto": Decimal("800000")})
    assert (r.relacion, r.vinculo_tabla) == (COMPLEMENTA, "ext_gob_fperm_etapa")


def test_cooperativas_anr_gas_y_gasifera_caida():
    gas = {"92": [("g1", nz.texto_norm("Primera etapa de red inaugurada"))]}
    v = Vinculador(_ref(gas=gas))
    base = {"ministerio": "COOPERATIVAS Y MUTUALES", "id_geo": "92"}
    assert v.vincular({**base, "accion": "AYUDA ECONOMICA NO REEMBOLSABLE"}).relacion == NUEVO
    assert v.vincular({**base, "accion": "PRIMERA ETAPA DE RED INAUGURADA"}).vinculo_clave == "g1"
    assert v.vincular({**base, "accion": "OTRA COSA DE GAS"}).relacion == REVISAR
    caida = Vinculador(_ref(gas=None))
    assert caida.vincular({**base, "accion": "PRIMERA ETAPA DE RED INAUGURADA"}).relacion == REVISAR


def test_anuncio_de_gobierno_ya_lo_tenemos():
    v = Vinculador(_ref(ascasu={45}))
    assert v.vincular_anuncio(45).relacion == YA
    assert v.vincular_anuncio(46).relacion == NUEVO


# ── sitio falso ──────────────────────────────────────────────────────────────


class SitioFalso:
    def __init__(self, acciones: list[dict], anuncios: list[dict] | None = None, deptos: dict | None = None):
        self.acciones = acciones
        self.anuncios = anuncios or []
        # departamento -> ids de anuncios
        self.deptos = deptos or {}
        self.total_mentiroso: int | None = None
        self.respuestas_429 = 0
        self.vencer_sesion_en: int | None = None
        self.logins = 0
        self.pedidos = 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.pedidos += 1
        path = req.url.path
        cuerpo = json.loads(req.content) if req.content else {}
        if path == "/api/auth/login":
            self.logins += 1
            if req.headers.get("origin") != "https://sitio.test":
                return httpx.Response(403, json={"error": "Origen no permitido"})
            if cuerpo.get("password") != "secreta":
                return httpx.Response(401, json={"error": "Usuario o contraseña incorrectos"})
            return httpx.Response(200, json={"ok": True, "siguiente": "/"})
        if path == "/api/auth/logout":
            return httpx.Response(200, json={})
        if self.respuestas_429:
            self.respuestas_429 -= 1
            return httpx.Response(429, headers={"Retry-After": "7"}, json={"error": "Demasiados pedidos"})
        if self.vencer_sesion_en is not None and self.pedidos >= self.vencer_sesion_en:
            self.vencer_sesion_en = None
            return httpx.Response(401, json={"error": "Sesión vencida"})
        if path == "/api/opciones":
            return httpx.Response(200, json={"departamentos": [{"valor": d, "cantidad": 1} for d in self.deptos],
                                             "localidades": []})
        if path == "/api/acciones/consulta":
            conteos: dict[str, int] = {}
            for a in self.acciones:
                conteos[a["Departamento"]] = conteos.get(a["Departamento"], 0) + 1
            return httpx.Response(200, json={"mapa": {"conteos": conteos}, "totalFilas": len(self.acciones)})
        if path == "/api/acciones/filas":
            return self._pagina(self.acciones, cuerpo, self.total_mentiroso)
        if path == "/api/anuncios/filas":
            deps = (cuerpo.get("territorio") or {}).get("departamentos") or []
            filas = [a for a in self.anuncios if not deps or a["id"] in self.deptos.get(deps[0], [])]
            return self._pagina(filas, cuerpo)
        return httpx.Response(404, json={})

    @staticmethod
    def _pagina(filas: list[dict], cuerpo: dict, total: int | None = None) -> httpx.Response:
        p, n = cuerpo["pagina"], cuerpo["porPagina"]
        return httpx.Response(200, json={"filas": filas[(p - 1) * n : p * n], "total": total or len(filas),
                                         "pagina": p, "porPagina": n})


async def _sin_dormir(_s: float) -> None:
    return None


@pytest.fixture
def at_settings(monkeypatch):
    monkeypatch.setattr(settings, "acciones_territorio_sync_enabled", True)
    monkeypatch.setattr(settings, "acciones_territorio_base_url", "https://sitio.test")
    monkeypatch.setattr(settings, "acciones_territorio_usuario", "u")
    monkeypatch.setattr(settings, "acciones_territorio_password", "secreta")
    monkeypatch.setattr(settings, "acciones_territorio_pausa_segundos", 0)

    async def resolver(items, origen, registrar_pendientes=True):
        assert origen == "acciones_territorio" and registrar_pendientes is False
        padron = {("SAN JUSTO", "BRINKMANN"): "269", ("PUNILLA", "COSQUIN"): "155"}
        return [(padron.get((d, l)), "exacto" if (d, l) in padron else "sin_match") for d, l in items]

    async def gas():
        return [{"id": "g1", "id_geo": "155", "accion": "Primera etapa de red inaugurada"}]

    monkeypatch.setattr(at_sync.geo_resolver, "resolver_localidades_estricto", resolver)
    monkeypatch.setattr(at_sync.gasifera_acciones, "leer_acciones_gas", gas)


async def _semillas(db):
    db.add_all([ExtAtEjeRegla(ministerio=m, tipo=t, eje=e, fundamento=f, validada=True) for m, t, e, f in REGLAS_SEMILLA])
    db.add_all([
        ExtGobLocalidad(codigo_indec="14182", nombre_gob="BRINKMANN", departamento_gob="SAN JUSTO", id_geo="269"),
        ExtGobLocalidad(codigo_indec="23021", nombre_gob="COSQUIN", departamento_gob="PUNILLA", id_geo="155"),
    ])
    db.add(ExtGobObra(id_obra="O1", codigo_indec="23021", localidad="COSQUIN", departamento="PUNILLA",
                      nombre="CONSTRUCCION - AUTOVIA PUNILLA - TRAMO SAN ROQUE"))
    db.add(ExtGobFocom(id_focom="F1", ocurrencia=1, codigo_indec="14182", monto=25000000))
    db.add(ExtGobFpermPrestamo(codigo_indec="14182", fecha=date(2025, 1, 1), monto_total=5000000))
    db.add(ExtGobAnuncio(ascasu=45, hash_contenido="x"))
    await db.commit()


def _acciones_base() -> list[dict]:
    return [
        _fila(),
        _fila(),  # idéntica: se conserva como segunda ocurrencia
        _fila(Ministerio="GOBIERNO", Tipo="ENVÍO DE FONDOS", Acción="FOCOM", **{"Monto Inversión": "$25.000.000"}),
        _fila(Ministerio="GOBIERNO", Tipo="ENVÍO DE FONDOS", Acción="FONDO PERMANENTE",
              **{"Monto Inversión": "$5.000.000"}),
        _fila(Ministerio="GOBIERNO", Tipo="ENVÍO DE FONDOS", Acción="FONDO PERMANENTE",
              **{"Monto Inversión": "$800.000"}),
        _fila(Departamento="PUNILLA", Localidad="COSQUIN", Localidad_Departamento="COSQUIN, PUNILLA",
              Ministerio="INFRAESTRUCTURA", Tipo="OBRA VIAL", Acción="AUTOVIA PUNILLA", TIPOLOGÍA="OBRA",
              Estado="EN EJECUCIÓN", AVANCE="40%"),
        _fila(Departamento="PUNILLA", Localidad="COSQUIN", Localidad_Departamento="COSQUIN, PUNILLA",
              Ministerio="COOPERATIVAS Y MUTUALES", Tipo=None, Acción="PRIMERA ETAPA DE RED INAUGURADA"),
        _fila(Localidad="TODO EL DEPARTAMENTO", Localidad_Departamento="TODO EL DEPARTAMENTO, SAN JUSTO",
              Ministerio="SALUD", Tipo="PROGRAMA", Acción="OPERATIVO"),
        _fila(Localidad="PARAJE PERDIDO", Localidad_Departamento="PARAJE PERDIDO, SAN JUSTO",
              Ministerio="NUEVO MINISTERIO", Tipo="X", Acción="Y"),
    ]


def _anuncios_base() -> list[dict]:
    return [
        {"id": 45, "fecha": "15/11/2026", "anio": 2026, "ambito": "LOCAL", "anuncio": "Anuncio de Gobierno",
         "estado": "CUMPLIDO", "estadoDesagregado": "Pagado", "ministerio": "Gobierno",
         "eje": "CÓRDOBA PRODUCTIVA Y DESARROLLISTA", "alcance": "Local", "fuentesAnuncio": ["https://prensa"]},
        {"id": 900, "fecha": "01/10/2026", "anio": 2026, "ambito": "LOCAL", "anuncio": "Anuncio de Salud",
         "estado": "PENDIENTE", "estadoDesagregado": "Pendiente", "ministerio": "Salud",
         "eje": "CÓRDOBA ACCESIBLE E INTEGRADA", "alcance": "Local"},
    ]


async def _correr(db, sitio: SitioFalso, modo: str = "diario") -> ExtAtSyncLog:
    return await at_sync.sincronizar(db, modo=modo, disparado_por="test",
                                     transport=httpx.MockTransport(sitio.handler), dormir=_sin_dormir)


async def _acciones(db) -> list[ExtAtAccion]:
    return list((await db.execute(select(ExtAtAccion).order_by(ExtAtAccion.id))).scalars().all())


# ── sincronización ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_primera_corrida_clasifica_y_vincula(db_session, at_settings):
    await _semillas(db_session)
    sitio = SitioFalso(_acciones_base(), _anuncios_base(), {"SAN JUSTO": [45, 900]})
    log = await _correr(db_session, sitio)

    assert log.estado == "ok", log.resumen
    assert (log.nuevas, log.acciones_leidas, log.acciones_total_origen) == (9, 9, 9)
    filas = await _acciones(db_session)
    assert len(filas) == 9
    por_accion = {(f.ministerio, f.accion, str(f.monto)): f for f in filas}

    focom = por_accion[("GOBIERNO", "FOCOM", "25000000.00")]
    assert (focom.relacion, focom.vinculo_tabla, focom.vinculo_clave) == ("ya_lo_tenemos", "ext_gob_focom", "F1|1")
    assert por_accion[("GOBIERNO", "FONDO PERMANENTE", "5000000.00")].relacion == "ya_lo_tenemos"
    assert por_accion[("GOBIERNO", "FONDO PERMANENTE", "800000.00")].relacion == "complementa"
    obra = next(f for f in filas if f.ministerio == "INFRAESTRUCTURA")
    assert (obra.relacion, obra.codigo_indec, obra.avance) == ("ya_lo_tenemos", "23021", Decimal("0.4000"))
    assert next(f for f in filas if f.ministerio == "COOPERATIVAS Y MUTUALES").vinculo_clave == "g1"

    edu = [f for f in filas if f.ministerio == "EDUCACION"]
    assert sorted(f.ocurrencia for f in edu) == [1, 2]
    assert all(f.relacion == "nuevo" and f.eje == "ACCESIBLE E INTEGRADA" and f.id_geo == "269" for f in edu)

    dep = next(f for f in filas if f.ministerio == "SALUD")
    assert (dep.nivel_territorial, dep.id_geo, dep.departamento) == ("departamento", None, "SAN JUSTO")
    paraje = next(f for f in filas if f.ministerio == "NUEVO MINISTERIO")
    assert (paraje.nivel_territorial, paraje.eje, paraje.localidad_origen) == ("departamento", None, "PARAJE PERDIDO")
    assert (log.sin_vincular, log.sin_eje) == (1, 1)

    anuncios = {a.id_origen: a for a in (await db_session.execute(select(ExtAtAnuncio))).scalars().all()}
    assert anuncios[45].relacion == "ya_lo_tenemos" and anuncios[45].vinculo_clave == "45"
    assert anuncios[45].eje == "CÓRDOBA PRODUCTIVA Y DESARROLLISTA"
    assert anuncios[900].relacion == "nuevo"
    territorio = (await db_session.execute(select(ExtAtAnuncioTerritorio))).scalars().all()
    assert {(t.id_origen, t.nivel_territorial, t.departamento) for t in territorio} == {
        (45, "departamento", "SAN JUSTO"), (900, "departamento", "SAN JUSTO")}
    assert sitio.logins == 1


@pytest.mark.asyncio
async def test_segunda_corrida_igual_no_da_altas_ni_bajas(db_session, at_settings):
    await _semillas(db_session)
    sitio = SitioFalso(_acciones_base(), _anuncios_base())
    await _correr(db_session, sitio)
    ids = [a.id for a in await _acciones(db_session)]
    random.Random(7).shuffle(sitio.acciones)  # el sitio puede devolver otro orden
    log = await _correr(db_session, sitio)
    assert (log.nuevas, log.actualizadas, log.dadas_de_baja, log.sin_cambios) == (0, 0, 0, 9)
    assert [a.id for a in await _acciones(db_session)] == ids


@pytest.mark.asyncio
async def test_cambio_de_estado_actualiza_en_el_lugar_y_deja_historial(db_session, at_settings):
    await _semillas(db_session)
    sitio = SitioFalso(_acciones_base())
    await _correr(db_session, sitio)
    sitio.acciones[5] = {**sitio.acciones[5], "Estado": "CUMPLIDO", "AVANCE": "100%", "Comentarios": "terminada"}
    log = await _correr(db_session, sitio)
    assert (log.nuevas, log.actualizadas) == (0, 1)
    obra = next(a for a in await _acciones(db_session) if a.ministerio == "INFRAESTRUCTURA")
    assert (obra.estado, obra.comentarios, obra.avance) == ("CUMPLIDO", "terminada", Decimal("1.0000"))
    hist = (await db_session.execute(select(ExtAtAccionEstadoHist))).scalars().one()
    assert (hist.accion_id, hist.estado_anterior, hist.estado_nuevo) == (obra.id, "EN EJECUCIÓN", "CUMPLIDO")


@pytest.mark.asyncio
async def test_lo_que_desaparece_se_da_de_baja_y_reaparece_reactivado(db_session, at_settings):
    await _semillas(db_session)
    sitio = SitioFalso(_acciones_base() + [_fila(Acción=f"EXTRA {i}") for i in range(20)])
    await _correr(db_session, sitio)
    quitada = sitio.acciones.pop()
    log = await _correr(db_session, sitio)
    assert log.dadas_de_baja == 1
    bajas = [a for a in await _acciones(db_session) if a.deleted_at is not None]
    assert [b.accion for b in bajas] == [quitada["Acción"]]
    sitio.acciones.append(quitada)
    log = await _correr(db_session, sitio)
    assert (log.reactivadas, log.nuevas) == (1, 0)
    assert all(a.deleted_at is None for a in await _acciones(db_session))


@pytest.mark.asyncio
async def test_corrida_incompleta_no_da_de_baja(db_session, at_settings):
    await _semillas(db_session)
    sitio = SitioFalso(_acciones_base())
    await _correr(db_session, sitio)
    sitio.acciones.pop()
    sitio.total_mentiroso = 9  # el sitio dice 9 pero entrega 8
    log = await _correr(db_session, sitio)
    assert log.estado == "parcial"
    assert log.dadas_de_baja == 0
    assert all(a.deleted_at is None for a in await _acciones(db_session))


@pytest.mark.asyncio
async def test_freno_si_cae_mas_del_diez_por_ciento(db_session, at_settings):
    await _semillas(db_session)
    sitio = SitioFalso(_acciones_base())
    await _correr(db_session, sitio)
    sitio.acciones = sitio.acciones[:5]
    log = await _correr(db_session, sitio)
    assert log.estado == "parcial" and log.dadas_de_baja == 0
    assert any("freno" in a for a in log.resumen["avisos"])


@pytest.mark.asyncio
async def test_resolvedor_caido_corta_sin_tocar_datos(db_session, at_settings, monkeypatch):
    await _semillas(db_session)

    async def caido(*_a, **_k):
        return None

    monkeypatch.setattr(at_sync.geo_resolver, "resolver_localidades_estricto", caido)
    with pytest.raises(FuenteError):
        await _correr(db_session, SitioFalso(_acciones_base()))
    assert await _acciones(db_session) == []
    log = (await db_session.execute(select(ExtAtSyncLog))).scalars().one()
    assert log.estado == "error" and "resolvedor" in log.error


@pytest.mark.asyncio
async def test_gasifera_caida_deja_cooperativas_en_revisar(db_session, at_settings, monkeypatch):
    await _semillas(db_session)

    async def sin_gas():
        return None

    monkeypatch.setattr(at_sync.gasifera_acciones, "leer_acciones_gas", sin_gas)
    log = await _correr(db_session, SitioFalso(_acciones_base()))
    coop = next(a for a in await _acciones(db_session) if a.ministerio == "COOPERATIVAS Y MUTUALES")
    assert coop.relacion == "revisar"
    assert log.estado == "parcial"


@pytest.mark.asyncio
async def test_corrida_en_curso_da_409(db_session, at_settings):
    db_session.add(ExtAtSyncLog(modo="diario", estado="en_curso"))
    await db_session.commit()
    with pytest.raises(at_sync.SyncEnCurso):
        await _correr(db_session, SitioFalso([]))


@pytest.mark.asyncio
async def test_corrida_colgada_no_bloquea(db_session, at_settings):
    await _semillas(db_session)
    db_session.add(ExtAtSyncLog(modo="diario", estado="en_curso",
                                iniciado_en=datetime.now(timezone.utc) - timedelta(hours=3)))
    await db_session.commit()
    log = await _correr(db_session, SitioFalso(_acciones_base()))
    assert log.estado == "ok"


@pytest.mark.asyncio
async def test_login_rechazado_es_error_de_fuente_sin_credenciales_en_el_log(db_session, at_settings, monkeypatch):
    monkeypatch.setattr(settings, "acciones_territorio_password", "otra")
    with pytest.raises(FuenteError):
        await _correr(db_session, SitioFalso([]))
    log = (await db_session.execute(select(ExtAtSyncLog))).scalars().one()
    assert log.estado == "error" and "otra" not in (log.error or "")


# ── cliente ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_cliente_espera_ante_429_y_reentra_ante_401():
    sitio = SitioFalso([_fila()])
    sitio.respuestas_429 = 2
    esperas: list[float] = []

    async def dormir(s):
        esperas.append(s)

    async with ClienteAccionesTerritorio("https://sitio.test", "u", "secreta", pausa_segundos=0,
                                         transport=httpx.MockTransport(sitio.handler), dormir=dormir) as c:
        d = await c.acciones_pagina({}, 1)
        assert len(d["filas"]) == 1
        assert c.reintentos_429 == 2 and esperas[:2] == [7.0, 7.0]
        sitio.vencer_sesion_en = sitio.pedidos + 1
        d = await c.acciones_pagina({}, 1)
        assert len(d["filas"]) == 1
    assert sitio.logins == 2


@pytest.mark.asyncio
async def test_cliente_sin_origen_correcto_falla():
    sitio = SitioFalso([])
    with pytest.raises(FuenteError, match="403"):
        async with ClienteAccionesTerritorio("https://otro.test", "u", "secreta",
                                             transport=httpx.MockTransport(sitio.handler)):
            pass


# ── endpoints internos ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_endpoint_sync_apagado_da_503(client):
    r = await client.post("/internal/datos-externos/acciones-territorio/sync")
    assert r.status_code == 503


@pytest.mark.asyncio
async def test_endpoint_modo_invalido_da_422(client):
    r = await client.post("/internal/datos-externos/acciones-territorio/sync", params={"modo": "otro"})
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_endpoint_sync_estado(client, db_session):
    db_session.add(ExtAtSyncLog(modo="diario", estado="ok", nuevas=3))
    await db_session.commit()
    r = await client.get("/internal/datos-externos/acciones-territorio/sync-estado")
    assert r.status_code == 200
    assert r.json()[0]["nuevas"] == 3


# ── endpoints del Tablero ────────────────────────────────────────────────────

URL = "/api/v1/datos-externos/tablero/acciones-territorio"


@pytest.fixture
async def cargado(db_session, at_settings):
    await _semillas(db_session)
    acciones = _acciones_base() + [_fila(Ministerio="BIOAGROINDUSTRIA", Tipo="OBRA", Acción="OBRA EN DOLARES",
                                         Moneda="USD", **{"Monto Inversión": "US$ 15.000"})]
    await _correr(db_session, SitioFalso(acciones, _anuncios_base(), {"SAN JUSTO": [45, 900]}))
    gob = (await db_session.execute(select(ExtGobAnuncio))).scalars().one()
    gob.codigo_indec, gob.estado, gob.anuncio = "14182", "Pagado", "Texto de nuestra planilla"
    await db_session.commit()


@pytest.mark.asyncio
async def test_resumen_no_muestra_ni_suma_lo_que_ya_tenemos(client, cargado):
    r = await client.get(f"{URL}/resumen")
    assert r.status_code == 200
    d = r.json()["acciones"]
    # 10 filas: 4 ya_lo_tenemos (FOCOM, préstamo FP, obra, gas) → 6 visibles; ninguna en revisar.
    assert (d["cantidad"], d["a_revisar"]) == (6, 0)
    montos = {m["moneda"]: m["monto"] for m in d["montos"]}
    # ARS: 2 × $1.000 (Educación) + $800.000 (FP complementa) + $1.000 × 2 (Salud y paraje) = 804.000
    assert montos == {"ARS": 804000.0, "USD": 15000.0}
    assert r.json()["anuncios"]["cantidad"] == 2


@pytest.mark.asyncio
async def test_filtro_por_localidad_y_por_departamento(client, cargado):
    loc = (await client.get(f"{URL}/acciones", params={"codigo_indec": "14182"})).json()
    assert {a["localidad"] for a in loc["items"]} == {"BRINKMANN"}
    dep = (await client.get(f"{URL}/acciones", params={"departamento": "San Justo"})).json()
    # El departamento incluye las acciones departamentales y las de parajes sin vincular.
    assert {"TODO EL DEPARTAMENTO", "PARAJE PERDIDO"} <= {a["localidad"] for a in dep["items"]}
    assert all(a["relacion"] != "ya_lo_tenemos" for a in dep["items"])
    assert all(a["departamento"] != "PUNILLA" for a in dep["items"])


@pytest.mark.asyncio
async def test_lista_trae_detalle_completo_y_moneda(client, cargado):
    d = (await client.get(f"{URL}/acciones", params={"ministerio": "BIOAGROINDUSTRIA"})).json()
    assert d["total"] == 1
    assert (d["items"][0]["moneda"], d["items"][0]["monto"]) == ("USD", 15000.0)


@pytest.mark.asyncio
async def test_anuncio_de_gobierno_toma_lo_nuestro(client, cargado):
    d = (await client.get(f"{URL}/anuncios", params={"codigo_indec": "14182"})).json()
    assert d["total"] == 1
    a = d["items"][0]
    assert (a["id_origen"], a["fuente"], a["anuncio"], a["estado_desagregado"]) == (
        45, "gobierno", "Texto de nuestra planilla", "Pagado")
    assert a["eje"] == "CÓRDOBA PRODUCTIVA Y DESARROLLISTA"
    todos = (await client.get(f"{URL}/anuncios", params={"departamento": "SAN JUSTO"})).json()
    assert todos["total"] == 2


@pytest.mark.asyncio
async def test_seccion_inexistente_404(client, cargado):
    assert (await client.get(f"{URL}/otra")).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("usuario", ["SUPERVISOR_USER", "CONSULTA_USER", "INVITADO_USER"])
async def test_solo_admin_y_autoridad(client, as_user, usuario):
    import tests.conftest as cf

    as_user(getattr(cf, usuario))
    assert (await client.get(f"{URL}/resumen")).status_code == 403
    as_user(cf.AUTORIDAD_USER)
    assert (await client.get(f"{URL}/resumen")).status_code == 200


@pytest.mark.asyncio
async def test_anuncios_de_gobierno_sin_localidad_no_entran_en_ningun_filtro(db_session, cargado):
    from app.acciones_territorio import service as sv

    gob = (await db_session.execute(select(ExtGobAnuncio))).scalars().one()
    gob.codigo_indec = None
    await db_session.commit()
    d = await sv.listar_anuncios(db_session, ["99999"], None, None, None, None, None, 10, 0)
    assert d.total == 0
