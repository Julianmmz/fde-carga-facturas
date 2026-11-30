"""Conexión síncrona al servidor MCP por stdio, para el agente y el script cliente.

Cada llamada abre una sesión, llama y la cierra: el servidor es un proceso local y barato de
lanzar (~1 s), y así el agente no mantiene un proceso vivo entre una pausa por aprobación y su
reanudación, que puede ocurrir en otro proceso u otro día.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from src.erp.sistema import RAIZ


@dataclass
class HerramientaMCP:
    nombre: str
    descripcion: str
    parametros: dict  # JSON Schema de entrada, tal como lo publica el servidor
    solo_lectura: bool  # True solo si el servidor lo declara (readOnlyHint=True)


def es_solo_lectura(herramienta) -> bool:
    """Falla cerrado: sin anotación, o con readOnlyHint distinto de True, cuenta como escritura.

    readOnlyHint es una pista del servidor, no una garantía: se le cree porque el servidor es
    nuestro. Con un servidor de terceros habría que mantener la lista de lecturas del lado del agente.
    """
    anotaciones = getattr(herramienta, "annotations", None)
    return bool(anotaciones and anotaciones.readOnlyHint is True)


@dataclass
class ResultadoMCP:
    ok: bool
    contenido: object  # el JSON que devolvió la herramienta, o el mensaje de error


def _parametros_servidor() -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "src.mcp_erp.servidor"],
        cwd=str(RAIZ),
        env={**os.environ, "PYTHONPATH": str(RAIZ)},
    )


async def _listar() -> list[HerramientaMCP]:
    async with stdio_client(_parametros_servidor()) as (lectura, escritura):
        async with ClientSession(lectura, escritura) as sesion:
            await sesion.initialize()
            respuesta = await sesion.list_tools()
    return [
        HerramientaMCP(t.name, t.description or "", t.inputSchema, es_solo_lectura(t)) for t in respuesta.tools
    ]


async def _llamar(nombre: str, argumentos: dict) -> ResultadoMCP:
    async with stdio_client(_parametros_servidor()) as (lectura, escritura):
        async with ClientSession(lectura, escritura) as sesion:
            await sesion.initialize()
            resultado = await sesion.call_tool(nombre, argumentos)
    if resultado.structuredContent is not None:
        contenido = resultado.structuredContent
        # FastMCP envuelve las listas y los tipos simples en {"result": ...}
        if set(contenido) == {"result"}:
            contenido = contenido["result"]
    else:
        texto = "\n".join(c.text for c in resultado.content if c.type == "text")
        try:
            contenido = json.loads(texto)
        except json.JSONDecodeError:
            contenido = texto
    return ResultadoMCP(ok=not resultado.isError, contenido=contenido)


def listar_herramientas() -> list[HerramientaMCP]:
    return asyncio.run(_listar())


def llamar_herramienta(nombre: str, argumentos: dict) -> ResultadoMCP:
    return asyncio.run(_llamar(nombre, argumentos))
