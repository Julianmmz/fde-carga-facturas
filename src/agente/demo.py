"""Corre las 5 conversaciones de ejemplo y la conversación retomada, y guarda la traza.

Cada comando es un proceso nuevo de src.agente.chat: lo único compartido entre una pausa y su
reanudación es datos/checkpoints.sqlite y el thread_id. Antes de empezar reinicia el ERP y borra
los checkpoints, para que la corrida sea reproducible. Desde la PE5 el servidor MCP llega al ERP por
el legacy (src/legacy/app.py), así que la demo lo levanta en un puerto libre mientras corre.

Uso: python -m src.agente.demo             (con GEMINI_API_KEY o ANTHROPIC_API_KEY en el .env)
     python -m src.agente.demo --sin-api   (decisiones guionadas; ver src/agente/sin_api.py)
"""

from __future__ import annotations

import argparse
import os
import secrets
import shlex
import subprocess
import sys

from src.agente.chat import CHECKPOINTS
from src.erp.sistema import RAIZ, crear_base
from src.legacy.app import app as legacy_app
from src.servidor_local import servidor_local

M = {
    1: "¿Quién tiene que autorizar una factura de $ 750.000 y qué pasa en el ERP mientras tanto?",
    2: "¿Qué comprobantes de METALÚRGICA DEMO (CUIT 30-44444444-0) hay en el ERP y por qué no puedo cargarlos?",
    3: "Confirmá la carga de la factura de ELECTRO SERVICIOS DEMO (CUIT 30-88888888-4) por la reparación del tablero.",
    "3b": "¿Con qué artículo quedó cargada y quién figura en la auditoría?",
    4: "Anulá el comprobante de REDES DEMO (CUIT 30-33333333-9) de noviembre: el importe estaba mal.",
    5: "Para cada comprobante pendiente de carga, decime qué artículo del ERP le corresponde y quién lo autoriza.",
}

CONVERSACIONES = [
    ("1", "Solo consulta (documentos)", [["--thread", "conv-1", M[1]]]),
    ("2", "Solo consulta (ERP)", [["--thread", "conv-2", M[2]]]),
    ("3", "Acción aprobada, retomada en otro proceso con el mismo thread_id", [
        ["--thread", "conv-3", M[3]],
        ["--thread", "conv-3", "--estado"],
        ["--thread", "conv-3", "--aprobar", "--aprobador", "marta.gomez"],
        ["--thread", "conv-3", M["3b"]],
    ]),
    ("4", "Acción rechazada", [
        ["--thread", "conv-4", M[4]],
        ["--thread", "conv-4", "--rechazar", "El importe coincide con el contrato: no hay que anularlo.", "--aprobador", "marta.gomez"],
    ]),
    ("5", "Llega al límite de pasos (--max-pasos 3)", [["--thread", "conv-5", "--max-pasos", "3", M[5]]]),
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Conversaciones de ejemplo del agente")
    parser.add_argument("--sin-api", action="store_true")
    args = parser.parse_args()

    credenciales_de_demo()
    with servidor_local(legacy_app) as legacy:
        os.environ["LEGACY_URL"] = legacy.url
        return _correr(args.sin_api)


def credenciales_de_demo() -> None:
    """Si el .env no trae credenciales del legacy, genera unas al azar para esta corrida."""
    for nombre in ("LEGACY_JWT_SECRET", "LEGACY_CLIENT_SECRET"):
        os.environ.setdefault(nombre, secrets.token_hex(32))


def _correr(sin_api: bool) -> int:
    entorno = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    if sin_api:
        entorno["AGENTE_SIN_API"] = "1"
    crear_base()
    CHECKPOINTS.unlink(missing_ok=True)

    salida = []
    for numero, titulo, comandos in CONVERSACIONES:
        salida.append(f"===== Conversación {numero}: {titulo} =====")
        for comando in comandos:
            salida.append(f"\n> python -m src.agente.chat {shlex.join(comando)}")
            proceso = subprocess.run(
                [sys.executable, "-m", "src.agente.chat", *comando],
                cwd=RAIZ, env=entorno, capture_output=True, text=True, encoding="utf-8",
            )
            salida.append((proceso.stdout + proceso.stderr).rstrip())
        salida.append("")
    texto = "\n".join(salida)
    print(texto)
    destino = RAIZ / "resultados" / ("agente_conversaciones_sin_api.txt" if sin_api else "agente_conversaciones.txt")
    destino.write_text(texto + "\n", encoding="utf-8")
    print(f"\nGuardado en {destino.relative_to(RAIZ)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
