"""Corrida de la integración de la PE5 con el modelo real: legacy, webhook, cola, agente y WhatsApp de prueba.

Levanta tres servidores HTTP reales en puertos libres de 127.0.0.1 (el legacy Tango simulado, el
webhook con su worker y el servidor de prueba de la API de WhatsApp) y recorre:
  1. un dato sucio antes y después del adaptador;
  2. un mensaje de WhatsApp de ejemplo que entra por el webhook, pasa por el agente y se responde;
  3. el mismo mensaje otra vez (event_id repetido);
  4. una firma inválida y un evento vencido;
  5. el legacy caído: el agente reintenta con tope y avisa.

Guarda todo en resultados/canal_demo.txt. Si el .env no trae los secretos del legacy y de
WhatsApp, genera unos al azar para la corrida (no hace falta ninguna cuenta de Meta).

Uso: python -m src.canal.demo   (con GEMINI_API_KEY o ANTHROPIC_API_KEY en el .env)
"""

from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path

import httpx

from src.erp.sistema import RAIZ, crear_base

SALIDA = RAIZ / "resultados" / "canal_demo.txt"
CANAL_DB = RAIZ / "datos" / "canal_demo.sqlite"
CHECKPOINTS = RAIZ / "datos" / "checkpoints_canal_demo.sqlite"

MENSAJE = "Hola, ¿por qué no puedo cargar la factura de METALÚRGICA DEMO (CUIT 30-44444444-0)?"
MENSAJE_CAIDO = "¿Qué facturas de TELCO DEMO (CUIT 30-55555555-1) están pendientes de carga?"


def _secretos() -> None:
    for nombre in ("LEGACY_JWT_SECRET", "LEGACY_CLIENT_SECRET", "WHATSAPP_APP_SECRET", "WHATSAPP_TOKEN"):
        os.environ.setdefault(nombre, secrets.token_hex(32))


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    _secretos()
    crear_base()
    for ruta in (CANAL_DB, CHECKPOINTS):
        ruta.unlink(missing_ok=True)
    os.environ["CANAL_CHECKPOINTS"] = str(CHECKPOINTS)

    # Imports después de fijar el entorno: el procesador lista las herramientas del servidor MCP,
    # que hereda LEGACY_URL y las credenciales de este proceso.
    from src.canal import whatsapp_prueba
    from src.canal.cola import Cola
    from src.canal.ejemplo import cuerpo, enviar_al_webhook, payload_texto
    from src.canal.procesador import ProcesadorAgente
    from src.canal.webhook import CABECERA_FIRMA, crear_app, firmar
    from src.erp.adaptador import antes_despues
    from src.legacy.app import app as legacy_app
    from src.servidor_local import ServidorLocal

    salida: list[str] = []

    def anotar(texto: str = "") -> None:
        print(texto)
        salida.append(texto)

    legacy = ServidorLocal(legacy_app).iniciar()
    whatsapp = ServidorLocal(whatsapp_prueba.app).iniciar()
    os.environ["LEGACY_URL"] = legacy.url
    os.environ["WHATSAPP_API_URL"] = whatsapp.url
    cola = Cola(CANAL_DB)
    procesador = ProcesadorAgente.desde_entorno()
    webhook = ServidorLocal(crear_app(cola, procesador)).iniciar()
    url_webhook = f"{webhook.url}/webhook"
    secreto = os.environ["WHATSAPP_APP_SECRET"]
    http = httpx.Client(timeout=10)

    def esperar_respuesta(event_id: str, segundos: float = 120) -> dict:
        limite = time.monotonic() + segundos
        while time.monotonic() < limite:
            evento = cola.evento(event_id)
            if evento and evento["estado"] in ("hecho", "fallido"):
                return evento
            time.sleep(0.2)
        raise RuntimeError(f"{event_id} no se procesó en {segundos} s")

    def post(titulo: str, payload: dict, firma: str | None = None) -> httpx.Response:
        respuesta = enviar_al_webhook(http, url_webhook, payload, secreto, firma)
        anotar(f"> POST /webhook  ({titulo})")
        anotar(f"< {respuesta.status_code} {json.dumps(respuesta.json(), ensure_ascii=False)}")
        return respuesta

    try:
        anotar(f"Corrida del {time.strftime('%d/%m/%Y %H:%M')}. Modelo del agente: {procesador.modelo}.")
        anotar(f"Legacy {legacy.url} · webhook {webhook.url} · WhatsApp de prueba {whatsapp.url}")

        anotar("\n===== 1. Dato sucio antes y después del adaptador (comprobante 4) =====\n")
        anotar(antes_despues(4))

        anotar("\n===== 2. Mensaje de WhatsApp → webhook → cola → agente → respuesta =====\n")
        payload = payload_texto(MENSAJE)
        datos = cuerpo(payload)
        anotar(f"{CABECERA_FIRMA}: {firmar(datos, secreto)[:23]}…  (HMAC-SHA256 del cuerpo con el app secret)")
        anotar(json.dumps(payload, ensure_ascii=False, indent=2))
        inicio = time.perf_counter()  # monotonic en Windows tiene ~15 ms de resolución
        respuesta = post("mensaje firmado, timestamp actual", payload)
        demora = f"{(time.perf_counter() - inicio) * 1000:.1f}".replace(".", ",")
        anotar(f"  (respondió en {demora} ms; el agente sigue en segundo plano)")
        event_id = respuesta.json()["encolados"][0]
        evento = esperar_respuesta(event_id)
        anotar(f"\nTraza del worker (evento {evento['estado']}, intentos={evento['intentos']}):")
        anotar(evento["traza"])
        enviados = http.get(f"{whatsapp.url}/_enviados").json()
        anotar("\nLo que recibió el servidor de prueba de WhatsApp (POST /v23.0/{phone_number_id}/messages):")
        anotar(json.dumps({k: enviados[-1][k] for k in ("messaging_product", "to", "type", "text")}, ensure_ascii=False, indent=2))

        anotar("\n===== 3. El mismo event_id otra vez (Meta reintenta la entrega) =====\n")
        post("mismo payload, mismo wamid", payload)
        time.sleep(1.5)
        anotar(f"Mensajes enviados por el canal: {len(http.get(f'{whatsapp.url}/_enviados').json())} (sigue siendo 1)")
        anotar(f"Eventos en la cola: {cola.contar()} (estado hecho: {cola.contar('hecho')})")

        anotar("\n===== 4. Firma inválida y evento vencido =====\n")
        post("firma de otro secreto", payload_texto("Anulá todo"), firma=firmar(cuerpo(payload_texto("x")), "otro-secreto"))
        post("timestamp de hace 6 minutos", payload_texto("Hola", timestamp=int(time.time()) - 360))
        anotar(f"Eventos en la cola: {cola.contar()} (no entró ninguno de los dos)")

        anotar("\n===== 5. Sistema del cliente caído =====\n")
        legacy.detener()
        anotar(f"(legacy detenido: {legacy.url} ya no responde)")
        respuesta = post("mensaje firmado, timestamp actual", payload_texto(MENSAJE_CAIDO))
        evento = esperar_respuesta(respuesta.json()["encolados"][0])
        anotar(f"\nTraza del worker (evento {evento['estado']}):")
        anotar(evento["traza"])
    finally:
        for servidor in (webhook, whatsapp, legacy):
            servidor.detener()

    SALIDA.write_text("\n".join(salida) + "\n", encoding="utf-8")
    print(f"\nGuardado en {SALIDA.relative_to(RAIZ)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
