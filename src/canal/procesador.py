"""Lo que hace el worker del webhook con cada mensaje: identificar, correr el agente y responder.

1. Identidad: el wa_id (número de quien escribe) se busca en datos/identidades.json. Un número
   desconocido recibe una respuesta fija y no llega al agente. El usuario y su rol salen de esa
   tabla, nunca del texto del mensaje: "soy marta.gomez de gerencia" no cambia nada.
2. Agente: el mismo grafo de la PE4, con un thread por número (whatsapp-<wa_id>) en su propio
   checkpointer, así la conversación sigue entre mensajes.
3. Respuesta: la final del agente o, si quedó pausado en una escritura, el aviso de que espera
   aprobación. Sale por src/canal/whatsapp.py (en desarrollo, al servidor de prueba).
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Callable

from langgraph.checkpoint.sqlite import SqliteSaver

from src.agente.chat import lineas
from src.agente.grafo import MAX_PASOS, construir_grafo, entrada_turno
from src.canal.whatsapp import enviar_texto
from src.erp.sistema import RAIZ

IDENTIDADES = RAIZ / "datos" / "identidades.json"

NO_HABILITADO = ("Hola. Este número no está habilitado para consultar el ERP de AgroDemo. "
                 "Pedile el alta a tu responsable de Administración.")
SOLO_TEXTO = "Por ahora solo puedo leer mensajes de texto."


def cargar_identidades(ruta: Path = IDENTIDADES) -> dict[str, dict]:
    datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    return {wa_id: {"id": u["id"], "rol": u["rol"]} for wa_id, u in datos.items() if not wa_id.startswith("_")}


class ProcesadorAgente:
    def __init__(self, cliente, herramientas, checkpointer, enviar: Callable[[str, str, str], str] = enviar_texto,
                 identidades: dict[str, dict] | None = None, max_pasos: int = MAX_PASOS):
        self.grafo = construir_grafo(cliente, herramientas, checkpointer)
        self.enviar = enviar
        self.identidades = identidades if identidades is not None else cargar_identidades()
        self.max_pasos = max_pasos
        self.modelo = getattr(cliente, "modelo", "?")

    @classmethod
    def desde_entorno(cls) -> ProcesadorAgente:
        from src.agente.herramientas import HerramientasReales
        from src.contratos import Resultado
        from src.motor import crear_cliente

        cliente = crear_cliente()
        if isinstance(cliente, Resultado):
            raise RuntimeError(cliente.mensaje)
        ruta = Path(os.environ.get("CANAL_CHECKPOINTS", RAIZ / "datos" / "checkpoints_canal.sqlite"))
        ruta.parent.mkdir(parents=True, exist_ok=True)
        # El worker es otro hilo que el que crea la conexión: un solo hilo la usa, pero sqlite3 lo exige.
        checkpointer = SqliteSaver(sqlite3.connect(ruta, check_same_thread=False))
        return cls(cliente, HerramientasReales(), checkpointer)

    def __call__(self, evento: dict) -> tuple[str, str]:
        wa_id = evento["wa_id"]
        traza = [f"[canal] {evento['event_id']} de {wa_id} ({evento.get('nombre') or 'sin nombre'}): {evento.get('texto')!r}"]
        usuario = self.identidades.get(wa_id)
        if usuario is None:
            traza.append("[canal] número no registrado: no se llama al agente")
            respuesta = NO_HABILITADO
        elif evento["tipo"] != "text" or not evento.get("texto"):
            respuesta = SOLO_TEXTO
        else:
            traza.append(f"[usuario {usuario['id']} / {usuario['rol']}] (identificado por el número, modelo {self.modelo})")
            respuesta = self._agente(evento["texto"], usuario, wa_id, traza)
        wamid = self.enviar(evento["phone_number_id"], wa_id, respuesta)
        traza.append(f"[canal] respuesta enviada a {wa_id} ({wamid}): {respuesta}")
        return respuesta, "\n".join(traza)

    def _agente(self, texto: str, usuario: dict, wa_id: str, traza: list[str]) -> str:
        config = {"configurable": {"thread_id": f"whatsapp-{wa_id}", "max_pasos": self.max_pasos}}
        estado = self.grafo.get_state(config)
        if estado.next:
            pendiente = estado.values.get("pendiente_aprobacion") or {}
            traza.append("[canal] el thread tiene una escritura esperando aprobación: no se abre otro turno")
            return (f"Todavía hay una acción esperando aprobación: {pendiente.get('resumen', '')} "
                    "Cuando un responsable la apruebe o la rechace, escribime de nuevo.")
        for paso in self.grafo.stream(entrada_turno(texto, usuario), config, stream_mode="updates"):
            for nodo, cambio in paso.items():
                traza.extend(lineas(nodo, cambio, self.max_pasos, largo=None))
        estado = self.grafo.get_state(config)
        if estado.next:
            pendiente = estado.values["pendiente_aprobacion"]
            return (f"Para eso necesito la aprobación de un responsable. Propuse: {pendiente['resumen']} "
                    "No se ejecuta nada hasta que alguien lo apruebe.")
        return estado.values["mensajes"][-1]["contenido"]
