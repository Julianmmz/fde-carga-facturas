"""Contratos del agente: lo que decide el modelo en cada paso y lo que devuelve una herramienta."""

from __future__ import annotations

import json
from enum import Enum

from pydantic import BaseModel, Field, ValidationInfo, model_validator

from src.contratos import Contrato, _rechazar


class TipoDecision(str, Enum):
    HERRAMIENTA = "herramienta"
    RESPONDER = "responder"


class Decision(Contrato):
    """Lo que devuelve el modelo en el nodo decidir. Se valida contra el catálogo real."""

    tipo: TipoDecision
    razon: str = Field(min_length=3, max_length=300)
    herramienta: str | None = None
    # Texto JSON y no objeto: Gemini no acepta objetos sin propiedades fijas en el esquema.
    argumentos_json: str | None = None
    respuesta: str | None = Field(default=None, max_length=1500)

    @model_validator(mode="after")
    def _coherencia(self, info: ValidationInfo) -> Decision:
        errores = []
        catalogo = (info.context or {}).get("herramientas")
        if self.tipo is TipoDecision.RESPONDER:
            if not self.respuesta or len(self.respuesta) < 10:
                errores.append(("respuesta", "para responder hace falta el texto de la respuesta"))
        else:
            if not self.herramienta:
                errores.append(("herramienta", "falta el nombre de la herramienta"))
            elif catalogo is not None and self.herramienta not in catalogo:
                errores.append(("herramienta", f"'{self.herramienta}' no está en el catálogo: {', '.join(catalogo)}"))
            try:
                argumentos = json.loads(self.argumentos_json or "{}")
                if not isinstance(argumentos, dict):
                    raise ValueError
            except ValueError:
                errores.append(("argumentos_json", "tiene que ser un objeto JSON, por ejemplo {\"comprobante_id\": 3}"))
        if errores:
            _rechazar(errores)
        return self

    @property
    def argumentos(self) -> dict:
        return json.loads(self.argumentos_json or "{}")


class Resultado(BaseModel):
    ok: bool
    contenido: object
    # El sistema del cliente no respondió después de los reintentos del adaptador (PE5). El agente
    # corta el turno y se lo dice al usuario, sin volver a llamar al modelo ni a la herramienta.
    sistema_caido: bool = False
