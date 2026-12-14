"""Webhook de entrada del canal WhatsApp: verifica, encola y responde 200; un worker procesa.

POST /webhook, con el formato de la WhatsApp Business Cloud API (Meta):
1. Firma: X-Hub-Signature-256 = "sha256=" + HMAC-SHA256(cuerpo crudo, app secret). Si no
   coincide → 401. Se calcula sobre los bytes recibidos, antes de parsear el JSON: re-serializarlo
   cambia espacios y orden, y la firma deja de coincidir.
2. Antigüedad: messages[].timestamp (segundos Unix) a más de 5 minutos del reloj → 401. Una firma
   válida no alcanza: un pedido capturado se podría reenviar más tarde tal cual (replay).
3. Deduplicación: event_id = id del mensaje (wamid…). Meta reintenta la entrega si no recibe el 200
   a tiempo; el mismo event_id se encola una sola vez (src/canal/cola.py).
4. Encola y responde 200 enseguida. El agente tarda segundos (modelo + ERP): si se procesara dentro
   del pedido, Meta cortaría por timeout y reenviaría, y el mensaje se procesaría dos veces.

GET /webhook responde la verificación de suscripción de Meta (hub.challenge).

Configuración: WHATSAPP_APP_SECRET (firma) y WHATSAPP_VERIFY_TOKEN (suscripción).
Uso: uvicorn src.canal.webhook:app --port 8702   (procesa con el agente: src/canal/procesador.py)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from src.canal.cola import Cola, Evento
from src.erp.sistema import RAIZ

VENTANA_SEGUNDOS = 300  # 5 minutos
CABECERA_FIRMA = "X-Hub-Signature-256"

log = logging.getLogger("webhook")

# Recibe un evento de la cola y devuelve (respuesta enviada al usuario, traza de lo que hizo).
Procesador = Callable[[dict], tuple[str, str]]


def firmar(cuerpo: bytes, secreto: str) -> str:
    return "sha256=" + hmac.new(secreto.encode(), cuerpo, hashlib.sha256).hexdigest()


def firma_valida(cuerpo: bytes, cabecera: str | None, secreto: str) -> bool:
    return bool(cabecera) and hmac.compare_digest(firmar(cuerpo, secreto), cabecera)


def extraer_eventos(datos: dict) -> list[Evento]:
    """Los mensajes entrantes del payload de Meta. Los avisos de estado (statuses) no son eventos."""
    eventos = []
    for entrada in datos.get("entry", []):
        for cambio in entrada.get("changes", []):
            valor = cambio.get("value", {})
            if cambio.get("field") != "messages":
                continue
            nombres = {c.get("wa_id"): c.get("profile", {}).get("name") for c in valor.get("contacts", [])}
            numero = valor.get("metadata", {}).get("phone_number_id", "")
            for m in valor.get("messages", []):
                eventos.append(Evento(
                    event_id=m["id"], phone_number_id=numero, wa_id=m["from"], nombre=nombres.get(m["from"]),
                    tipo=m.get("type", ""), texto=(m.get("text") or {}).get("body"), timestamp=int(m["timestamp"]),
                ))
    return eventos


class Trabajador:
    """Un hilo que vacía la cola. Un solo hilo: los mensajes de una persona se procesan en orden."""

    def __init__(self, cola: Cola, procesador: Procesador):
        self.cola = cola
        self.procesador = procesador
        self._aviso = threading.Event()
        self._parar = threading.Event()
        self._hilo = threading.Thread(target=self._bucle, daemon=True, name="trabajador-webhook")

    def iniciar(self) -> None:
        self._hilo.start()

    def avisar(self) -> None:
        self._aviso.set()

    def detener(self) -> None:
        self._parar.set()
        self._aviso.set()
        self._hilo.join(timeout=30)

    def _bucle(self) -> None:
        while not self._parar.is_set():
            fila = self.cola.tomar()
            if fila is None:
                self._aviso.wait(timeout=1.0)
                self._aviso.clear()
                continue
            evento = dict(fila)
            try:
                respuesta, traza = self.procesador(evento)
                self.cola.terminar(evento["event_id"], respuesta, traza)
            except Exception as exc:  # un evento que falla no puede tirar abajo el worker
                log.error("evento %s falló: %s", evento["event_id"], exc)
                self.cola.fallar(evento["event_id"], "".join(traceback.format_exception_only(exc)).strip())


def crear_app(cola: Cola, procesador: Procesador, secreto: str | None = None,
              verify_token: str | None = None, reloj: Callable[[], float] = time.time) -> FastAPI:
    trabajador = Trabajador(cola, procesador)

    @asynccontextmanager
    async def vida(_app):
        trabajador.iniciar()
        yield
        trabajador.detener()

    app = FastAPI(title="Webhook del canal WhatsApp", lifespan=vida)
    app.state.cola = cola
    app.state.trabajador = trabajador

    def _secreto() -> str:
        valor = secreto or os.environ.get("WHATSAPP_APP_SECRET")
        if not valor:
            raise RuntimeError("Falta WHATSAPP_APP_SECRET: sin él no se puede verificar ninguna firma.")
        return valor

    @app.get("/webhook")
    def verificar_suscripcion(
        modo: str = Query(alias="hub.mode"), token: str = Query(alias="hub.verify_token"),
        desafio: str = Query(alias="hub.challenge"),
    ):
        esperado = verify_token or os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
        if modo == "subscribe" and esperado and hmac.compare_digest(token, esperado):
            return PlainTextResponse(desafio)
        return JSONResponse({"error": "token de verificación incorrecto"}, status_code=403)

    @app.post("/webhook")
    async def recibir(request: Request):
        cuerpo = await request.body()
        if not firma_valida(cuerpo, request.headers.get(CABECERA_FIRMA), _secreto()):
            log.warning("webhook rechazado: firma inválida")
            return JSONResponse({"error": "firma inválida"}, status_code=401)
        try:
            eventos = extraer_eventos(json.loads(cuerpo))
        except (ValueError, KeyError, TypeError) as exc:
            return JSONResponse({"error": f"payload con formato inesperado: {exc}"}, status_code=400)

        ahora = reloj()
        vencidos = [e.event_id for e in eventos if abs(ahora - e.timestamp) > VENTANA_SEGUNDOS]
        if vencidos:
            log.warning("webhook rechazado: eventos fuera de la ventana de 5 minutos %s", vencidos)
            return JSONResponse({"error": "evento vencido (más de 5 minutos)", "event_ids": vencidos}, status_code=401)

        nuevos = [e.event_id for e in eventos if cola.encolar(e)]
        if nuevos:
            trabajador.avisar()
        duplicados = [e.event_id for e in eventos if e.event_id not in nuevos]
        return {"recibidos": len(eventos), "encolados": nuevos, "duplicados": duplicados}

    return app


def _app_desde_entorno() -> FastAPI:
    """La app que levanta uvicorn: cola en datos/canal.sqlite y el agente real como procesador."""
    from src.canal.procesador import ProcesadorAgente

    ruta = Path(os.environ.get("CANAL_DB", RAIZ / "datos" / "canal.sqlite"))
    # uvicorn importa la app desde adentro de su event loop, y armar el procesador lista las
    # herramientas MCP con asyncio.run(): ahí falla con "asyncio.run() cannot be called from a running
    # event loop" y el proceso muere al arrancar. En otro hilo no hay loop corriendo.
    with ThreadPoolExecutor(max_workers=1) as hilo:
        procesador = hilo.submit(ProcesadorAgente.desde_entorno).result()
    return crear_app(Cola(ruta), procesador)


def __getattr__(nombre: str):
    # `uvicorn src.canal.webhook:app` crea la app recién al pedirla: importar el módulo en los tests
    # no levanta el agente ni exige las claves.
    if nombre == "app":
        return _app_desde_entorno()
    raise AttributeError(nombre)
