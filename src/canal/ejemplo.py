"""Mensajes de ejemplo con el formato de la WhatsApp Business Cloud API, firmados como lo hace Meta.

El payload sigue la referencia de webhooks de Meta para un mensaje de texto
(developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/text):
object → entry[] → changes[] → value { messaging_product, metadata, contacts[], messages[] }.
Todos los números e ids son ficticios.
"""

from __future__ import annotations

import json
import time
import uuid

import httpx

from src.canal.webhook import CABECERA_FIRMA, firmar

WABA_ID = "102290129340398"  # cuenta de WhatsApp Business (ficticia)
NUMERO_EMPRESA = {"display_phone_number": "5493415550000", "phone_number_id": "106540352242922"}


def nuevo_wamid() -> str:
    return "wamid.HBgL" + uuid.uuid4().hex.upper()


def payload_texto(texto: str, wa_id: str = "5493415550101", nombre: str = "Ana Pérez",
                  event_id: str | None = None, timestamp: int | None = None) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": WABA_ID,
            "changes": [{
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": dict(NUMERO_EMPRESA),
                    "contacts": [{"profile": {"name": nombre}, "wa_id": wa_id}],
                    "messages": [{
                        "from": wa_id,
                        "id": event_id or nuevo_wamid(),
                        "timestamp": str(int(timestamp if timestamp is not None else time.time())),
                        "type": "text",
                        "text": {"body": texto},
                    }],
                },
                "field": "messages",
            }],
        }],
    }


def cuerpo(payload: dict) -> bytes:
    """Los bytes que se firman y se mandan: la firma es sobre exactamente estos bytes."""
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def enviar_al_webhook(http: httpx.Client, url: str, payload: dict, secreto: str, firma: str | None = None) -> httpx.Response:
    datos = cuerpo(payload)
    cabeceras = {"Content-Type": "application/json", CABECERA_FIRMA: firma if firma is not None else firmar(datos, secreto)}
    return http.post(url, content=datos, headers=cabeceras)
