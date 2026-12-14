"""Levanta una app ASGI con uvicorn en un hilo, en un puerto libre de 127.0.0.1.

Lo usan los tests que necesitan HTTP de verdad (el servidor MCP es otro proceso y llega al legacy
por la red) y las demos, que levantan el legacy, el webhook y el servidor de prueba de WhatsApp.
"""

from __future__ import annotations

import socket
import threading
import time
from contextlib import contextmanager

import uvicorn


class ServidorLocal:
    def __init__(self, app, puerto: int = 0):
        if not puerto:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                puerto = s.getsockname()[1]
        self.puerto = puerto
        self.url = f"http://127.0.0.1:{puerto}"
        self._servidor = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=puerto, log_level="warning"))
        self._hilo: threading.Thread | None = None

    def iniciar(self) -> ServidorLocal:
        self._servidor.should_exit = False
        self._hilo = threading.Thread(target=self._servidor.run, daemon=True)
        self._hilo.start()
        limite = time.monotonic() + 10
        while not self._servidor.started:
            if time.monotonic() > limite or not self._hilo.is_alive():
                raise RuntimeError(f"No arrancó el servidor en {self.url}")
            time.sleep(0.05)
        return self

    def detener(self) -> None:
        self._servidor.should_exit = True
        if self._hilo:
            self._hilo.join(timeout=10)
        self._servidor.started = False


@contextmanager
def servidor_local(app, puerto: int = 0):
    servidor = ServidorLocal(app, puerto).iniciar()
    try:
        yield servidor
    finally:
        servidor.detener()
