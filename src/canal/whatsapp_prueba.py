"""Servidor de prueba que imita el endpoint de envío de la WhatsApp Cloud API. Solo para desarrollo.

Acepta POST /{versión}/{phone_number_id}/messages con el mismo cuerpo y la misma respuesta que la
API real, valida el Bearer (WHATSAPP_TOKEN) y guarda lo recibido. GET /_enviados lo muestra:
así se ve qué le habría llegado al usuario por WhatsApp.

Uso: uvicorn src.canal.whatsapp_prueba:app --port 8703
"""

from __future__ import annotations

import hmac
import os
import threading
import uuid
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="WhatsApp Cloud API (servidor de prueba)")

_enviados: list[dict] = []
_candado = threading.Lock()


class Texto(BaseModel):
    body: str = Field(min_length=1, max_length=4096)
    preview_url: bool = False


class Mensaje(BaseModel):
    messaging_product: Literal["whatsapp"]
    recipient_type: Literal["individual"] = "individual"
    to: str = Field(pattern=r"^\d{8,15}$")
    type: Literal["text"]
    text: Texto


@app.post("/{version}/{phone_number_id}/messages")
def enviar(version: str, phone_number_id: str, mensaje: Mensaje, authorization: str | None = Header(default=None)):
    esperado = os.environ.get("WHATSAPP_TOKEN", "")
    if not esperado or not authorization or not hmac.compare_digest(authorization, f"Bearer {esperado}"):
        raise HTTPException(401, "token de acceso inválido")
    wamid = f"wamid.PRUEBA{uuid.uuid4().hex[:20].upper()}"
    with _candado:
        _enviados.append({"version": version, "phone_number_id": phone_number_id, "id": wamid, **mensaje.model_dump()})
    return {"messaging_product": "whatsapp", "contacts": [{"input": mensaje.to, "wa_id": mensaje.to}], "messages": [{"id": wamid}]}


@app.get("/_enviados")
def enviados() -> list[dict]:
    with _candado:
        return list(_enviados)
