"""Conversación con el agente desde la terminal, con traza de pasos y estado persistente.

Cada invocación es un proceso nuevo: el estado se guarda en datos/checkpoints.sqlite con el
thread_id, así que una conversación pausada por aprobación se retoma con otro comando.

Uso:
  python -m src.agente.chat --thread t1 --usuario ana.perez --rol analista "mensaje"
  python -m src.agente.chat --thread t1 --aprobar --aprobador marta.gomez
  python -m src.agente.chat --thread t1 --rechazar "motivo" --aprobador marta.gomez
  python -m src.agente.chat --thread t1 --estado        (muestra el estado guardado)
  --max-pasos N                                          (límite del bucle; por defecto 6)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from src.agente.grafo import MAX_PASOS, construir_grafo, entrada_turno
from src.agente.herramientas import HerramientasReales
from src.contratos import Resultado
from src.erp.sistema import RAIZ
from src.motor import crear_cliente

CHECKPOINTS = Path(os.environ.get("AGENTE_CHECKPOINTS", RAIZ / "datos" / "checkpoints.sqlite"))


def _corto(valor, largo: int | None = 160) -> str:
    texto = json.dumps(valor, ensure_ascii=False) if not isinstance(valor, str) else valor
    return texto if largo is None or len(texto) <= largo else texto[:largo] + "…"


def lineas(nodo: str, cambio: dict, max_pasos: int, largo: int | None = 160) -> list[str]:
    """La traza de un paso del grafo. La usan la terminal y el canal de WhatsApp (src/canal/procesador.py).

    `largo` recorta argumentos y resultados de herramientas en la terminal; el canal guarda la traza
    completa (largo=None) porque es su registro de lo que pasó con cada mensaje."""
    salida = []
    agregar = salida.append
    if nodo == "__interrupt__":
        pendiente = cambio[0].value
        agregar("[pedir_aprobacion] PAUSA: el grafo espera una decisión humana (interrupt)")
        agregar(f"    acción:     {pendiente['herramienta']}")
        agregar(f"    parámetros: {json.dumps(pendiente['parametros'], ensure_ascii=False)}")
        agregar(f"    resumen:    {pendiente['resumen']}")
        agregar(f"    por qué:    {pendiente['razon']}")
        return salida
    cambio = cambio or {}
    accion = cambio.get("accion") or {}
    if nodo == "decidir":
        paso = cambio.get("pasos", "-")
        if accion.get("tipo") == "herramienta":
            agregar(f"[decidir {paso}/{max_pasos}] herramienta {accion['herramienta']} {_corto(accion['argumentos'], largo)}")
            agregar(f"    razón: {accion['razon']}")
        elif accion.get("tipo") == "responder":
            agregar(f"[decidir {paso}/{max_pasos}] responder — razón: {accion['razon']}")
        elif accion.get("tipo") == "limite":
            agregar(f"[decidir] LÍMITE: ya se usaron {accion['max_pasos']} de {accion['max_pasos']} pasos, no se llama al modelo")
        else:
            agregar(f"[decidir] ERROR: {accion.get('mensaje')}")
    elif nodo == "ejecutar_herramienta":
        for m in cambio.get("mensajes", []):
            estado = "ok" if m["ok"] else "ERROR"
            agregar(f"[ejecutar_herramienta] {m['nombre']} → {estado}: {_corto(m['contenido'], largo)}")
    elif nodo == "pedir_aprobacion":
        for m in cambio.get("mensajes", []):
            agregar(f"[pedir_aprobacion] {m['contenido']}")
    elif nodo == "responder":
        for m in cambio.get("mensajes", []):
            agregar(f"[responder] {m['contenido']}")
    return salida


def imprimir(nodo: str, cambio: dict, max_pasos: int) -> None:
    for linea in lineas(nodo, cambio, max_pasos):
        print(linea)


def correr(grafo, entrada, config: dict, max_pasos: int) -> None:
    for evento in grafo.stream(entrada, config, stream_mode="updates"):
        for nodo, cambio in evento.items():
            imprimir(nodo, cambio, max_pasos)
    estado = grafo.get_state(config)
    if estado.next:
        print(f"\n(thread {config['configurable']['thread_id']} pausado en {list(estado.next)}; "
              "retomalo con --aprobar o --rechazar)")


def mostrar_estado(grafo, config: dict) -> None:
    estado = grafo.get_state(config)
    if not estado.values:
        print("No hay nada guardado para ese thread_id.")
        return
    valores = estado.values
    print(f"thread_id={config['configurable']['thread_id']}  próximo nodo={list(estado.next) or 'ninguno (terminado)'}")
    print(f"usuario={valores['usuario']}  pasos={valores['pasos']}  "
          f"pendiente_aprobacion={'sí' if valores.get('pendiente_aprobacion') else 'no'}")
    print(f"mensajes ({len(valores['mensajes'])}):")
    for m in valores["mensajes"]:
        if m["rol"] == "herramienta":
            print(f"  [herramienta {m['nombre']}] {_corto(m['contenido'], 100)}")
        else:
            print(f"  [{m['rol']}] {_corto(m['contenido'], 140)}")


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Agente supervisado de carga de facturas")
    parser.add_argument("mensaje", nargs="?")
    parser.add_argument("--thread", required=True, help="thread_id de la conversación")
    parser.add_argument("--usuario", default="ana.perez")
    parser.add_argument("--rol", choices=["analista", "gerencia"], default="analista")
    parser.add_argument("--max-pasos", type=int, default=MAX_PASOS)
    parser.add_argument("--aprobar", action="store_true")
    parser.add_argument("--rechazar", metavar="MOTIVO")
    parser.add_argument("--aprobador", default="marta.gomez")
    parser.add_argument("--estado", action="store_true")
    args = parser.parse_args()

    config = {"configurable": {"thread_id": args.thread, "max_pasos": args.max_pasos}}
    CHECKPOINTS.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(CHECKPOINTS, check_same_thread=False) as conexion:
        checkpointer = SqliteSaver(conexion)
        if args.estado:
            mostrar_estado(construir_grafo(None, _CatalogoVacio(), checkpointer), config)
            return 0

        sin_api = os.environ.get("AGENTE_SIN_API") == "1"
        if sin_api:
            from src.agente.sin_api import ModeloGuion

            cliente = ModeloGuion()
        else:
            cliente = crear_cliente()
            if isinstance(cliente, Resultado):
                print(cliente.mensaje, file=sys.stderr)
                return 1
        print(f"(modelo: {cliente.modelo})")
        grafo = construir_grafo(cliente, HerramientasReales(sin_api=sin_api), checkpointer)

        if args.aprobar or args.rechazar:
            if not grafo.get_state(config).next:
                print("Ese thread no tiene ninguna acción esperando aprobación.", file=sys.stderr)
                return 1
            decision = {"aprobada": args.aprobar, "aprobador": args.aprobador, "motivo": args.rechazar}
            print(f"(retomo el thread {args.thread} con la decisión de {args.aprobador})")
            correr(grafo, Command(resume=decision), config, args.max_pasos)
        elif args.mensaje:
            if grafo.get_state(config).next:
                print("Ese thread tiene una acción esperando aprobación: usá --aprobar o --rechazar.", file=sys.stderr)
                return 1
            print(f"[usuario {args.usuario} / {args.rol}] {args.mensaje}")
            usuario = {"id": args.usuario, "rol": args.rol}
            correr(grafo, entrada_turno(args.mensaje, usuario), config, args.max_pasos)
        else:
            parser.error("indicá un mensaje, --aprobar, --rechazar o --estado")
    return 0


class _CatalogoVacio:
    def catalogo(self):
        return []

    def ejecutar(self, *_):
        raise RuntimeError


if __name__ == "__main__":
    raise SystemExit(main())
