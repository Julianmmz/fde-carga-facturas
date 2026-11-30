"""Modo demostración sin clave de API (AGENTE_SIN_API=1).

Reemplaza SOLO lo que necesita una API externa:
- El modelo: ModeloGuion devuelve decisiones escritas de antemano en datos/guion_demo.json, según
  el último mensaje del usuario y el número de paso. Pasan por la misma validación (Decision)
  que las del modelo real.
- Los embeddings: buscar_documentos usa solo la rama BM25 de la búsqueda híbrida, sobre una
  colección de ChromaDB en memoria. El filtro por rol en la consulta a la base es el mismo.

Todo lo demás es real: el grafo, el interrupt, el checkpointer en SQLite, el servidor MCP por
stdio y el ERP. Para la corrida con el modelo real, sacar AGENTE_SIN_API y poner GEMINI_API_KEY.
"""

from __future__ import annotations

import json
import re

from src.erp.sistema import RAIZ
from src.proveedores import RespuestaLLM

GUION = RAIZ / "datos" / "guion_demo.json"


class ModeloGuion:
    modelo = "guion-sin-api"

    def __init__(self, ruta=GUION):
        self._guion = json.loads(ruta.read_text(encoding="utf-8"))

    def generar(self, sistema: str, usuario: str, esquema: dict) -> RespuestaLLM:
        paso = int(re.search(r"Pasos usados: (\d+) de", usuario).group(1))
        mensaje = re.findall(r"^\[usuario\] (.*)$", usuario, re.M)[-1]
        decisiones = self._guion.get(mensaje)
        if decisiones is None:
            decision = {"tipo": "responder", "razon": "sin guion", "respuesta": "Ese mensaje no está en el guion de la demostración sin API."}
        else:
            decision = decisiones[min(paso, len(decisiones) - 1)]
        # Tokens en 0: no hubo llamada a ningún modelo, así que tampoco costo.
        return RespuestaLLM(json.dumps(decision, ensure_ascii=False), self.modelo, 0, 0, 0)


class _SinEmbeddings:
    """La colección necesita un vector por fragmento; la rama BM25 no los usa."""

    def documentos(self, textos, titulos):
        return [[1.0, 0.0] for _ in textos]

    def consulta(self, texto):
        raise RuntimeError("sin API no hay búsqueda vectorial")


def coleccion_en_memoria():
    import chromadb

    from src.rag.ingesta import ingestar

    return ingestar(chroma=chromadb.EphemeralClient(), embedder=_SinEmbeddings(), nombre="demo_sin_api")
