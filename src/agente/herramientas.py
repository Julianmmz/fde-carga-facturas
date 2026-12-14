"""Catálogo del agente: buscar_documentos (el RAG de la PE3) + las herramientas del servidor MCP.

El agente no conoce las herramientas del ERP de antemano: las lista del servidor MCP al arrancar
y le pasa al modelo sus descripciones y esquemas tal como los publica el servidor.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Protocol

from src.agente.contratos import Resultado
from src.erp.adaptador import MARCA_CAIDO
from src.mcp_erp import conexion

# Parámetros que no elige el modelo: los completa el agente con datos de la sesión.
INYECTADOS = {"usuario"}
MAX_CARACTERES = 3000  # resultado de una herramienta que vuelve al prompt


@dataclass
class Herramienta:
    nombre: str
    descripcion: str
    parametros: dict
    # Por defecto, escritura: una herramienta que no se declara de solo lectura pide aprobación.
    # Antes había una lista ESCRITURA escrita a mano acá: una escritura nueva en el servidor que
    # nadie sumara a esa lista se ejecutaba sin aprobación humana.
    solo_lectura: bool = False

    @property
    def escritura(self) -> bool:
        return not self.solo_lectura


class Herramientas(Protocol):
    def catalogo(self) -> list[Herramienta]: ...

    def ejecutar(self, nombre: str, argumentos: dict, usuario: dict) -> Resultado: ...


BUSCAR_DOCUMENTOS = Herramienta(
    nombre="buscar_documentos",
    descripcion=(
        "LECTURA. Busca en los documentos internos del cliente (matriz de autorización, procedimiento "
        "de carga, catálogo de artículos, equivalencias proveedor → artículo del ERP y, solo para "
        "Gerencia, presupuesto por área) y devuelve los fragmentos más relevantes con su id. Usar "
        "para normas, umbrales, quién autoriza, qué artículo corresponde a un proveedor. No sirve "
        "para el estado de un comprobante: eso está en el ERP."
    ),
    parametros={
        "type": "object",
        "properties": {"pregunta": {"type": "string", "minLength": 5, "description": "Qué buscar, en lenguaje natural, con CUIT o códigos si los hay."}},
        "required": ["pregunta"],
    },
    solo_lectura=True,
)


def _sin_inyectados(parametros: dict) -> dict:
    visibles = copy.deepcopy(parametros)
    for nombre in INYECTADOS:
        visibles.get("properties", {}).pop(nombre, None)
        if nombre in visibles.get("required", []):
            visibles["required"].remove(nombre)
    return visibles


class HerramientasReales:
    """RAG local + servidor MCP del ERP por stdio."""

    def __init__(self, sin_api: bool = False):
        self._sin_api = sin_api
        self._coleccion = None
        self._catalogo = [BUSCAR_DOCUMENTOS] + [
            Herramienta(h.nombre, h.descripcion, _sin_inyectados(h.parametros), h.solo_lectura)
            for h in conexion.listar_herramientas()
        ]

    def catalogo(self) -> list[Herramienta]:
        return self._catalogo

    def ejecutar(self, nombre: str, argumentos: dict, usuario: dict) -> Resultado:
        if nombre == BUSCAR_DOCUMENTOS.nombre:
            return self._buscar_documentos(argumentos.get("pregunta", ""), usuario)
        resultado = conexion.llamar_herramienta(nombre, argumentos)
        # El error viaja por MCP como texto: la marca es la única forma de distinguir "el ERP está
        # caído" de "el ERP rechazó la operación", que el modelo sí tiene que explicar.
        caido = not resultado.ok and MARCA_CAIDO in str(resultado.contenido)
        return Resultado(ok=resultado.ok, contenido=resultado.contenido, sistema_caido=caido)

    def _buscar_documentos(self, pregunta: str, usuario: dict) -> Resultado:
        from src.proveedores import ErrorProveedor
        from src.rag.busqueda import Modo, buscar
        from src.rag.contratos import Usuario

        opciones = {}
        if self._sin_api:  # solo BM25 sobre una colección en memoria: ver src/agente/sin_api.py
            from src.agente.sin_api import coleccion_en_memoria

            self._coleccion = self._coleccion or coleccion_en_memoria()
            opciones = {"coleccion": self._coleccion, "modo": Modo.PALABRAS}
        try:
            fragmentos = buscar(pregunta, Usuario.model_validate(usuario), 4, **opciones)
        except ErrorProveedor as exc:
            return Resultado(ok=False, contenido=exc.mensaje)
        return Resultado(ok=True, contenido=[
            {"fragmento_id": f.fragmento_id, "seccion": f.seccion, "texto": f.texto} for f in fragmentos
        ])
