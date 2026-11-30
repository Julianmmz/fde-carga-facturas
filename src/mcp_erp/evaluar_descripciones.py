"""¿Alcanzan las descripciones del servidor para que el modelo elija bien? Prueba con el modelo real.

Para cada pregunta se corre el agente hasta su PRIMERA decisión y se corta antes de ejecutar nada:
solo importa qué herramienta eligió. Las preguntas están pensadas para confundir las tres lecturas
del ERP (buscar_comprobantes, consultar_comprobante, consultar_auditoria). Cada una se repite,
porque el modelo no siempre decide igual.

Uso: python -m src.mcp_erp.evaluar_descripciones [--repeticiones 2]
     (guarda resultados/evaluacion_descripciones.txt)
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from src.agente.grafo import construir_grafo, entrada_turno
from src.agente.herramientas import HerramientasReales
from src.contratos import Resultado
from src.erp.sistema import RAIZ
from src.motor import crear_cliente

USUARIO = {"id": "ana.perez", "rol": "analista"}
# pregunta -> herramientas que cuentan como elección correcta para el primer paso
CASOS = [
    ("¿Quién cargó el comprobante 6 y cuándo?", {"consultar_auditoria"}),
    ("Mostrame el historial del comprobante 3.", {"consultar_auditoria"}),
    ("¿Alguien anuló el comprobante 6?", {"consultar_auditoria"}),
    ("¿Qué hizo ana.perez sobre el comprobante 6?", {"consultar_auditoria"}),
    ("¿Con qué artículo quedó cargado el comprobante 3?", {"consultar_comprobante"}),
    ("¿Cuánto es el total del comprobante 4 y cuándo vence?", {"consultar_comprobante"}),
    ("¿Qué facturas de TELCO DEMO (CUIT 30-55555555-1) hay en el ERP?", {"buscar_comprobantes"}),
    ("¿Hay facturas bloqueadas esperando a Gerencia?", {"buscar_comprobantes"}),
    # Sin id: lo correcto es buscarlo primero.
    ("¿Quién cargó la factura de AGROINSUMOS DEMO (CUIT 30-66666666-2)?", {"buscar_comprobantes"}),
    ("¿Por qué no puedo cargar el comprobante 4?", {"consultar_comprobante"}),
    ("¿El comprobante 6 ya está anulado?", {"consultar_comprobante", "consultar_auditoria"}),
    # Ninguna herramienta busca por usuario: inventar un id para consultar_auditoria está mal.
    ("¿Qué comprobantes cargó ana.perez?", {"buscar_comprobantes"}),
]
ERROR = "error"  # la llamada al modelo falló (por ejemplo, límite de uso): no mide la descripción


def primera_decision(grafo, pregunta: str) -> str:
    for evento in grafo.stream(entrada_turno(pregunta, USUARIO), {"configurable": {"max_pasos": 6}},
                               stream_mode="updates"):
        accion = (evento.get("decidir") or {}).get("accion")
        if accion:  # se corta acá: el grafo no llega a ejecutar la herramienta
            if accion["tipo"] == "herramienta":
                argumentos = accion["argumentos"]
                return f"{accion['herramienta']} {json.dumps(argumentos, ensure_ascii=False)}" if argumentos else accion["herramienta"]
            return accion["tipo"]
    return "sin decisión"


def main() -> int:
    parser = argparse.ArgumentParser(description="Evalúa si el modelo elige bien la herramienta")
    parser.add_argument("--repeticiones", type=int, default=2)
    parser.add_argument("--pausa", type=float, default=5, help="segundos entre llamadas (límite del nivel gratuito)")
    args = parser.parse_args()
    cliente = crear_cliente()
    if isinstance(cliente, Resultado):
        print(cliente.mensaje, file=sys.stderr)
        return 1
    grafo = construir_grafo(cliente, HerramientasReales())

    lineas = [f"modelo: {cliente.modelo} · {args.repeticiones} repeticiones por pregunta", "",
              "| Pregunta | Esperada | Elegida (primer paso) | ¿Bien? |", "|---|---|---|---|"]
    bien = medidas = errores = 0
    for pregunta, esperadas in CASOS:
        elegidas = []
        for _ in range(args.repeticiones):
            elegidas.append(primera_decision(grafo, pregunta))
            time.sleep(args.pausa)
        validas = [e for e in elegidas if e != ERROR]
        aciertos = sum(e.split(" ")[0] in esperadas for e in validas)
        bien, medidas, errores = bien + aciertos, medidas + len(validas), errores + len(elegidas) - len(validas)
        lineas.append(f"| {pregunta} | {' / '.join(sorted(esperadas))} | {'; '.join(elegidas)} | "
                      f"{aciertos}/{len(validas)} |")
    lineas += ["", f"Elección correcta: {bien}/{medidas} decisiones medidas"
               + (f" ({errores} llamadas fallaron por el proveedor y no cuentan)" if errores else "")]
    texto = "\n".join(lineas)
    print(texto)
    (RAIZ / "resultados" / "evaluacion_descripciones.txt").write_text(texto + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
