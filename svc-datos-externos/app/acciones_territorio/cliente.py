"""Cliente de solo lectura del sitio Acciones en Territorio (spec §1.1, §4.3).

- Login propio con usuario y contraseña; sesión por cookie. El sitio exige `Origin` y
  `Referer` propios (sin ellos, 403 "Origen no permitido").
- Limita la velocidad: pausa fija entre pedidos y, ante 429, espera `Retry-After` o un
  backoff creciente. Ante 401 vuelve a entrar una sola vez por pedido.
- Un cliente nuevo por corrida (lección de auditoría #30). Nunca escribe en el sitio.
"""
import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

logger = logging.getLogger(__name__)

POR_PAGINA = 50


class FuenteError(Exception):
    """La fuente no respondió como se esperaba; la corrida no puede seguir."""


class ClienteAccionesTerritorio:
    def __init__(
        self,
        base_url: str,
        usuario: str,
        password: str,
        pausa_segundos: float = 1.5,
        espera_429_inicial: float = 20,
        espera_429_max: float = 300,
        max_reintentos: int = 12,
        timeout: float = 60,
        transport: httpx.AsyncBaseTransport | None = None,
        dormir: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ):
        self.base = base_url.rstrip("/")
        self._usuario = usuario
        self._password = password
        self.pausa = pausa_segundos
        self.espera_429_inicial = espera_429_inicial
        self.espera_429_max = espera_429_max
        self.max_reintentos = max_reintentos
        self._dormir = dormir
        self.pedidos = 0
        self.reintentos_429 = 0
        self._http = httpx.AsyncClient(
            base_url=self.base,
            timeout=timeout,
            transport=transport,
            headers={
                "User-Agent": "gestorcooperativo-sync-solo-lectura",
                "Origin": self.base,
                "Referer": self.base + "/",
                "Content-Type": "application/json",
            },
        )

    async def __aenter__(self) -> "ClienteAccionesTerritorio":
        await self.login()
        return self

    async def __aexit__(self, *exc: object) -> None:
        try:
            await self._http.post("/api/auth/logout")
        except Exception:  # noqa: BLE001 — cerrar sesión es cortesía, no debe ocultar el error real
            pass
        await self._http.aclose()

    async def login(self) -> None:
        self.pedidos += 1
        r = await self._http.post("/api/auth/login", json={"usuario": self._usuario, "password": self._password})
        if r.status_code != 200:
            # Nunca se loguean las credenciales; solo el código y el mensaje del sitio.
            try:
                msg = r.json().get("error")
            except Exception:  # noqa: BLE001
                msg = None
            raise FuenteError(f"login rechazado ({r.status_code}): {msg or 'sin detalle'}")

    async def _pedir(self, metodo: str, path: str, cuerpo: dict | None = None) -> Any:
        espera = self.espera_429_inicial
        relogueado = False
        for _ in range(self.max_reintentos):
            self.pedidos += 1
            r = await self._http.request(metodo, path, json=cuerpo)
            if r.status_code == 200:
                await self._dormir(self.pausa)
                return r.json()
            if r.status_code == 401 and not relogueado:
                logger.info("acciones_territorio: sesión vencida, se vuelve a entrar")
                relogueado = True
                await self.login()
                continue
            if r.status_code == 429:
                self.reintentos_429 += 1
                ra = r.headers.get("Retry-After")
                w = float(ra) if ra and ra.replace(".", "", 1).isdigit() else espera
                logger.info("acciones_territorio: 429 en %s, espera %.0f s", path, w)
                await self._dormir(w)
                espera = min(espera * 2, self.espera_429_max)
                continue
            if r.status_code >= 500:
                await self._dormir(espera)
                espera = min(espera * 2, self.espera_429_max)
                continue
            raise FuenteError(f"{path} respondió {r.status_code}")
        raise FuenteError(f"{path}: demasiados reintentos")

    async def opciones(self) -> dict:
        return await self._pedir("GET", "/api/opciones")

    async def acciones_consulta(self, filtros: dict) -> dict:
        return await self._pedir("POST", "/api/acciones/consulta", {"filtros": filtros})

    async def acciones_pagina(self, filtros: dict, pagina: int) -> dict:
        return await self._pedir(
            "POST", "/api/acciones/filas", {"filtros": filtros, "pagina": pagina, "porPagina": POR_PAGINA}
        )

    async def anuncios_pagina(self, territorio: dict, pagina: int) -> dict:
        return await self._pedir(
            "POST", "/api/anuncios/filas",
            {"territorio": territorio, "filtros": {}, "pagina": pagina, "porPagina": POR_PAGINA},
        )

    async def todas_las_paginas(self, pedir_pagina: Callable[[int], Awaitable[dict]]) -> tuple[list[dict], int, bool]:
        """(filas, total informado, completa). `completa` = se leyeron todas las páginas y la
        cantidad coincide con el total que informa el sitio."""
        filas: list[dict] = []
        pagina, total = 1, 0
        while True:
            d = await pedir_pagina(pagina)
            total = int(d.get("total") or 0)
            lote = d.get("filas") or []
            filas.extend(lote)
            if not lote or pagina * POR_PAGINA >= total:
                break
            pagina += 1
        return filas, total, len(filas) == total


FILTROS_TODO = {
    "departamentos": [], "localidades": [], "ministerios": [], "estados": [], "tipos": [],
    "texto": "", "incluirDepartamentales": True,
}
