"""Agente supervisado en LangGraph: decide, actúa con herramientas y pide aprobación para escribir.

    decidir ──► ejecutar_herramienta ──► decidir      (lectura: se ejecuta directo)
    decidir ──► pedir_aprobacion ──► ejecutar_herramienta / responder   (escritura: interrupt)
    decidir ──► responder ──► END                     (respuesta, límite de pasos o error)
    ejecutar_herramienta ──► responder                (PE5: el ERP no responde tras los reintentos)

El estado vive en un checkpointer (SQLite): una conversación pausada por aprobación, o terminada,
se retoma con el mismo thread_id desde otro proceso.

Uso: python -m src.agente.grafo --mermaid   (exporta el diagrama a resultados/grafo_agente.mmd)
"""

from __future__ import annotations

import argparse
import json
import logging
import operator
import os
from typing import Annotated, Literal, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from src.agente.contratos import Decision, TipoDecision
from src.agente.herramientas import MAX_CARACTERES, Herramientas
from src.erp.adaptador import INTENTOS
from src.erp.sistema import RAIZ
from src.motor import FalloLLM, Medidor, generar_validado
from src.prompts import PLANTILLA_AGENTE, PLANTILLA_REINTENTO_AGENTE, PROMPT_SISTEMA_AGENTE
from src.proveedores import ClienteLLM

MAX_PASOS = int(os.environ.get("AGENTE_MAX_PASOS", 6))

log = logging.getLogger("agente")


class Estado(TypedDict):
    mensajes: Annotated[list[dict], operator.add]  # historial: usuario, agente, herramienta, aprobación
    usuario: dict  # {"id": ..., "rol": ...}: viene de la sesión, no del modelo
    pasos: int  # decisiones tomadas en este turno
    pendiente_aprobacion: dict | None  # la escritura que espera a una persona
    accion: dict | None  # lo último que decidió el grafo (herramienta, respuesta, límite, rechazo)


def _texto(mensaje: dict) -> str:
    rol = mensaje["rol"]
    if rol == "herramienta":
        contenido = json.dumps(mensaje["contenido"], ensure_ascii=False)
        if len(contenido) > MAX_CARACTERES:
            contenido = contenido[:MAX_CARACTERES] + " …(recortado)"
        estado = "ok" if mensaje["ok"] else "ERROR"
        return f"[resultado de {mensaje['nombre']} ({estado})] {contenido}"
    return f"[{rol}] {mensaje['contenido']}"


def _catalogo(herramientas: Herramientas) -> str:
    return "\n\n".join(
        f"- {h.nombre}{' (ESCRITURA: requiere aprobación humana)' if h.escritura else ''}\n"
        f"  {h.descripcion.strip()}\n  parámetros: {json.dumps(h.parametros, ensure_ascii=False)}"
        for h in herramientas.catalogo()
    )


def _pesos(importe: float) -> str:
    """$ 101.640,00: separadores argentinos, solo sobre el número (no sobre el resto del texto)."""
    return "$ " + f"{importe:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _resumen(nombre: str, argumentos: dict, detalle: dict | None) -> str:
    """Lo que ve la persona que aprueba: qué se va a hacer, sobre qué comprobante y con qué datos."""
    if detalle:
        sobre = (
            f"comprobante {detalle['id']}: {detalle['razon_social']} (CUIT {detalle['cuit']}), "
            f"tipo {detalle['tipo_comprobante']} {detalle['punto_venta']:05d}-{detalle['numero']:08d}, "
            f"total {_pesos(detalle['total'])}, estado {detalle['estado']}"
        )
    else:
        sobre = f"comprobante {argumentos.get('comprobante_id')} (no se pudo leer su detalle)"
    if nombre == "confirmar_carga":
        return f"Confirmar la carga del {sobre}, con el artículo {argumentos.get('articulo_erp')}."
    if nombre == "anular_comprobante":
        return f"Anular el {sobre}. Motivo: {str(argumentos.get('motivo', '')).rstrip('.')}."
    return f"Ejecutar {nombre} con {json.dumps(argumentos, ensure_ascii=False)}."


def construir_grafo(cliente: ClienteLLM, herramientas: Herramientas, checkpointer=None):
    catalogo = {h.nombre: h for h in herramientas.catalogo()}

    def decidir(estado: Estado, config: RunnableConfig) -> dict:
        max_pasos = config.get("configurable", {}).get("max_pasos", MAX_PASOS)
        if estado["pasos"] >= max_pasos:
            return {"accion": {"tipo": "limite", "max_pasos": max_pasos}}

        mensaje = PLANTILLA_AGENTE.format(
            usuario=estado["usuario"]["id"], rol=estado["usuario"]["rol"],
            pasos=estado["pasos"], max_pasos=max_pasos, catalogo=_catalogo(herramientas),
            conversacion="\n".join(_texto(m) for m in estado["mensajes"]),
        )
        medidor = Medidor(cliente.modelo)
        try:
            decision = generar_validado(
                cliente, PROMPT_SISTEMA_AGENTE, mensaje, Decision, medidor,
                PLANTILLA_REINTENTO_AGENTE, {"herramientas": list(catalogo)},
            )
        except FalloLLM as fallo:
            return {"pasos": estado["pasos"] + 1, "accion": {"tipo": "error", "mensaje": fallo.mensaje}}
        metricas = medidor.metricas().model_dump(include={"modelo", "intentos", "costo_usd", "latencia_ms"})
        pasos = estado["pasos"] + 1

        if decision.tipo is TipoDecision.RESPONDER:
            return {"pasos": pasos, "accion": {
                "tipo": "responder", "respuesta": decision.respuesta, "razon": decision.razon, "metricas": metricas,
            }}

        argumentos = decision.argumentos
        herramienta = catalogo[decision.herramienta]
        if herramienta.escritura:
            argumentos["usuario"] = estado["usuario"]["id"]  # lo pone la sesión, nunca el modelo
        accion = {
            "tipo": "herramienta", "herramienta": herramienta.nombre, "argumentos": argumentos,
            "razon": decision.razon, "metricas": metricas,
        }
        registro = {"rol": "agente", "contenido": f"llamo a {herramienta.nombre} {json.dumps(argumentos, ensure_ascii=False)}"}
        if not herramienta.escritura:
            return {"pasos": pasos, "accion": accion, "mensajes": [registro]}

        # Escritura: se arma lo que va a ver la persona. Leer el detalle es una lectura, no necesita permiso.
        detalle = None
        if "comprobante_id" in argumentos:
            leido = herramientas.ejecutar("consultar_comprobante", {"comprobante_id": argumentos["comprobante_id"]}, estado["usuario"])
            detalle = leido.contenido if leido.ok else None
        pendiente = {
            "herramienta": herramienta.nombre,
            "parametros": argumentos,
            "resumen": _resumen(herramienta.nombre, argumentos, detalle),
            "razon": decision.razon,
        }
        return {"pasos": pasos, "accion": accion, "pendiente_aprobacion": pendiente, "mensajes": [registro]}

    def pedir_aprobacion(estado: Estado) -> dict:
        pendiente = estado["pendiente_aprobacion"]
        # El grafo se detiene acá y guarda el estado. Sigue cuando alguien llama con
        # Command(resume={"aprobada": bool, "aprobador": str, "motivo": str | None}).
        respuesta = interrupt(pendiente)
        aprobada = bool(respuesta.get("aprobada"))
        aprobador = respuesta.get("aprobador", "desconocido")
        motivo = respuesta.get("motivo")
        texto = f"{aprobador} {'APROBÓ' if aprobada else 'RECHAZÓ'} {pendiente['herramienta']} {json.dumps(pendiente['parametros'], ensure_ascii=False)}"
        if motivo:
            texto += f". Motivo del rechazo: {motivo}"
        registro = {"rol": "aprobacion", "contenido": texto}
        decidido = {**pendiente, "aprobada": aprobada, "aprobador": aprobador, "motivo": motivo}
        if aprobada:
            return {"mensajes": [registro], "pendiente_aprobacion": decidido}
        return {"mensajes": [registro], "pendiente_aprobacion": None, "accion": {"tipo": "rechazada", **decidido}}

    def ejecutar_herramienta(estado: Estado) -> dict:
        accion = estado["accion"]
        nombre, argumentos = accion["herramienta"], accion["argumentos"]
        if catalogo[nombre].escritura:
            pendiente = estado.get("pendiente_aprobacion") or {}
            # Defensa extra: una escritura solo pasa con una aprobación de esa misma acción.
            if not (pendiente.get("aprobada") and pendiente.get("parametros") == argumentos):
                raise RuntimeError(f"{nombre} sin aprobación humana: no se ejecuta")
        resultado = herramientas.ejecutar(nombre, argumentos, estado["usuario"])
        cambio = {
            "mensajes": [{"rol": "herramienta", "nombre": nombre, "ok": resultado.ok, "contenido": resultado.contenido}],
            "pendiente_aprobacion": None,
        }
        if resultado.sistema_caido:
            # El adaptador ya reintentó con tope: volver a decidir haría que el modelo pruebe otra
            # herramienta contra el mismo ERP caído y gaste pasos. Se corta y se avisa.
            cambio["accion"] = {"tipo": "caido", "herramienta": nombre, "escritura": catalogo[nombre].escritura}
        return cambio

    def responder(estado: Estado) -> dict:
        accion = estado["accion"] or {}
        tipo = accion.get("tipo")
        if tipo == "responder":
            texto = accion["respuesta"]
        elif tipo == "limite":
            hechas = [m["contenido"].removeprefix("llamo a ") for m in estado["mensajes"][_inicio_turno(estado):] if m["rol"] == "agente"]
            texto = (
                f"Llegué al máximo de {accion['max_pasos']} pasos sin terminar de resolver la consulta, "
                "así que me detengo acá. No ejecuté ninguna acción sobre el ERP. "
                f"Alcancé a hacer: {'; '.join(hechas) or 'nada'}. "
                "Dividí la consulta en partes más chicas o derivala a un analista."
            )
        elif tipo == "caido":
            if accion["escritura"]:
                efecto = ("No pude confirmar que la operación haya quedado registrada: antes de volver a "
                          "pedirla, consultá el comprobante cuando el sistema vuelva.")
            else:
                efecto = "No se modificó nada."
            texto = (
                f"No pude completar la acción: el ERP de la empresa no responde (probé {INTENTOS} veces "
                f"con {accion['herramienta']}). {efecto} Intentá de nuevo en unos minutos."
            )
        elif tipo == "rechazada":
            texto = (
                f"No ejecuté la acción porque {accion['aprobador']} la rechazó"
                f"{': ' + accion['motivo'].rstrip('.') if accion.get('motivo') else ''}. "
                f"La acción propuesta era: {accion['resumen']} El ERP quedó sin cambios."
            )
        else:
            texto = f"No pude completar la consulta: {accion.get('mensaje', 'error inesperado').rstrip('.')}. No se modificó nada."
        return {"mensajes": [{"rol": "agente", "contenido": texto, "final": True}]}

    def _ruta_decision(estado: Estado) -> Literal["lectura", "escritura", "fin / límite / error"]:
        accion = estado["accion"]
        if accion["tipo"] != "herramienta":
            return "fin / límite / error"
        return "escritura" if catalogo[accion["herramienta"]].escritura else "lectura"

    def _ruta_resultado(estado: Estado) -> Literal["sigue", "sistema caído"]:
        return "sistema caído" if (estado["accion"] or {}).get("tipo") == "caido" else "sigue"

    def _ruta_aprobacion(estado: Estado) -> Literal["aprobada", "rechazada"]:
        return "rechazada" if estado["accion"]["tipo"] == "rechazada" else "aprobada"

    grafo = StateGraph(Estado)
    grafo.add_node("decidir", decidir)
    grafo.add_node("ejecutar_herramienta", ejecutar_herramienta)
    grafo.add_node("pedir_aprobacion", pedir_aprobacion)
    grafo.add_node("responder", responder)
    grafo.add_edge(START, "decidir")
    grafo.add_conditional_edges("decidir", _ruta_decision, {
        "lectura": "ejecutar_herramienta", "escritura": "pedir_aprobacion", "fin / límite / error": "responder",
    })
    grafo.add_conditional_edges("pedir_aprobacion", _ruta_aprobacion, {
        "aprobada": "ejecutar_herramienta", "rechazada": "responder",
    })
    # El bucle: vuelve a decidir con el resultado, salvo que el sistema del cliente esté caído.
    grafo.add_conditional_edges("ejecutar_herramienta", _ruta_resultado, {
        "sigue": "decidir", "sistema caído": "responder",
    })
    grafo.add_edge("responder", END)
    return grafo.compile(checkpointer=checkpointer)


def _inicio_turno(estado: Estado) -> int:
    """Índice del último mensaje del usuario: lo que pasó en este turno."""
    for i in range(len(estado["mensajes"]) - 1, -1, -1):
        if estado["mensajes"][i]["rol"] == "usuario":
            return i
    return 0


def entrada_turno(mensaje: str, usuario: dict) -> dict:
    """Estado inicial de un turno nuevo: suma el mensaje al historial y reinicia el contador de pasos."""
    return {
        "mensajes": [{"rol": "usuario", "contenido": mensaje}],
        "usuario": usuario, "pasos": 0, "pendiente_aprobacion": None, "accion": None,
    }


class _SinModelo:
    modelo = "sin-modelo"

    def generar(self, *_):
        raise RuntimeError("solo para dibujar el grafo")


class _SinHerramientas:
    def catalogo(self):
        return []

    def ejecutar(self, *_):
        raise RuntimeError("solo para dibujar el grafo")


def main() -> int:
    parser = argparse.ArgumentParser(description="Exporta el diagrama del grafo")
    parser.add_argument("--mermaid", action="store_true")
    parser.parse_args()
    mermaid = construir_grafo(_SinModelo(), _SinHerramientas()).get_graph().draw_mermaid()
    destino = RAIZ / "resultados" / "grafo_agente.mmd"
    destino.write_text(mermaid, encoding="utf-8")
    print(mermaid)
    print(f"Guardado en {destino.relative_to(RAIZ)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
