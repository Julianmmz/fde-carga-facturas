"""Envío de mensajes de texto por la WhatsApp Business Cloud API.

POST {WHATSAPP_API_URL}/{versión}/{phone_number_id}/messages con un Bearer token. En desarrollo
WHATSAPP_API_URL apunta al servidor de prueba (src/canal/whatsapp_prueba.py), así que no hace
falta una cuenta de Meta. En producción sería https://graph.facebook.com.

Configuración: WHATSAPP_API_URL, WHATSAPP_TOKEN y WHATSAPP_API_VERSION (v23.0 por defecto).
"""

from __future__ import annotations

import os

import httpx

MAX_CARACTERES = 4096  # límite del cuerpo de un mensaje de texto de WhatsApp


class ErrorEnvio(Exception):
    pass


def enviar_texto(phone_number_id: str, para: str, texto: str, http: httpx.Client | None = None) -> str:
    """Manda un texto y devuelve el id del mensaje (wamid) que asigna la API."""
    base = os.environ.get("WHATSAPP_API_URL")
    token = os.environ.get("WHATSAPP_TOKEN")
    if not base or not token:
        raise ErrorEnvio("Faltan WHATSAPP_API_URL o WHATSAPP_TOKEN: no hay a dónde mandar la respuesta.")
    version = os.environ.get("WHATSAPP_API_VERSION", "v23.0")
    cuerpo = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": para,
        "type": "text",
        "text": {"preview_url": False, "body": texto[:MAX_CARACTERES]},
    }
    cliente = http or httpx.Client(timeout=10)
    respuesta = cliente.post(f"{base.rstrip('/')}/{version}/{phone_number_id}/messages", json=cuerpo,
                             headers={"Authorization": f"Bearer {token}"})
    if respuesta.status_code != 200:
        raise ErrorEnvio(f"La API de WhatsApp respondió {respuesta.status_code}: {respuesta.text[:200]}")
    return respuesta.json()["messages"][0]["id"]
