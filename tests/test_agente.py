"""Agente PE4: bucle con límite, aprobación humana, estado persistente y servidor MCP (sin API)."""

import json
import sqlite3

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from src.agente.contratos import Resultado
from src.agente.grafo import construir_grafo, entrada_turno
from src.agente.herramientas import BUSCAR_DOCUMENTOS, Herramienta
from src.erp import sistema
from src.proveedores import RespuestaLLM

USUARIO = {"id": "ana.perez", "rol": "analista"}


class ModeloGuion:
    """ClienteLLM que devuelve decisiones escritas de antemano y registra cada llamada."""

    modelo = "gemini-3.5-flash-lite"

    def __init__(self, *decisiones: dict):
        self.decisiones = list(decisiones)
        self.llamadas = 0

    def generar(self, sistema_, usuario, esquema):
        self.llamadas += 1
        decision = self.decisiones.pop(0) if len(self.decisiones) > 1 else self.decisiones[0]
        return RespuestaLLM(json.dumps(decision), self.modelo, 100, 20, 0)


def herramienta(nombre, **argumentos):
    return {"tipo": "herramienta", "razon": "paso de prueba", "herramienta": nombre, "argumentos_json": json.dumps(argumentos)}


def responder(texto="Listo, esta es la respuesta final."):
    return {"tipo": "responder", "razon": "ya está", "respuesta": texto}


class HerramientasERP:
    """Las funciones reales del ERP sobre una base temporal, sin lanzar el proceso MCP."""

    def __init__(self):
        self.ejecutadas = []

    LECTURAS = ("buscar_comprobantes", "consultar_comprobante", "consultar_auditoria")
    ESCRITURAS = ("confirmar_carga", "anular_comprobante")

    def catalogo(self):
        return [BUSCAR_DOCUMENTOS] + [
            Herramienta(n, n, {}, solo_lectura=n in self.LECTURAS) for n in self.LECTURAS + self.ESCRITURAS
        ]

    def ejecutar(self, nombre, argumentos, usuario):
        self.ejecutadas.append(nombre)
        if nombre == "buscar_documentos":
            return Resultado(ok=True, contenido=[{"fragmento_id": "equivalencias_proveedores#01", "texto": "ART-4410"}])
        try:
            return Resultado(ok=True, contenido=getattr(sistema, nombre)(**argumentos))
        except sistema.ErrorERP as exc:
            return Resultado(ok=False, contenido=str(exc))


@pytest.fixture(autouse=True)
def erp(tmp_path, monkeypatch):
    monkeypatch.setenv("ERP_DB", str(tmp_path / "erp.sqlite"))
    sistema.crear_base()


def _config(max_pasos=6, thread="t1"):
    return {"configurable": {"thread_id": thread, "max_pasos": max_pasos}}


def _final(grafo, config):
    return grafo.get_state(config).values["mensajes"][-1]["contenido"]


CONFIRMAR = herramienta("confirmar_carga", comprobante_id=1, articulo_erp="ART-4410")


def test_solo_consulta_no_pide_aprobacion():
    modelo = ModeloGuion(herramienta("buscar_comprobantes", estado="pendiente_carga"), responder())
    grafo = construir_grafo(modelo, HerramientasERP(), InMemorySaver())
    grafo.invoke(entrada_turno("¿Qué está pendiente?", USUARIO), _config())
    estado = grafo.get_state(_config())
    assert not estado.next and estado.values["pasos"] == 2
    assert _final(grafo, _config()) == "Listo, esta es la respuesta final."


def test_la_escritura_pausa_antes_de_ejecutar_y_muestra_parametros():
    herramientas = HerramientasERP()
    grafo = construir_grafo(ModeloGuion(CONFIRMAR, responder()), herramientas, InMemorySaver())
    resultado = grafo.invoke(entrada_turno("Confirmá la carga del 1", USUARIO), _config())
    pendiente = resultado["__interrupt__"][0].value
    assert pendiente["herramienta"] == "confirmar_carga"
    assert pendiente["parametros"] == {"comprobante_id": 1, "articulo_erp": "ART-4410", "usuario": "ana.perez"}
    # Regresión: el formato de importes cambiaba también "S.R.L." por "S,R,L,".
    assert "ELECTRO SERVICIOS DEMO S.R.L." in pendiente["resumen"] and "$ 101.640,00" in pendiente["resumen"]
    assert "ART-4410" in pendiente["resumen"]
    assert grafo.get_state(_config()).next == ("pedir_aprobacion",)
    assert "confirmar_carga" not in herramientas.ejecutadas
    assert sistema.consultar_comprobante(1)["estado"] == "pendiente_carga"


def test_aprobada_ejecuta_la_escritura():
    grafo = construir_grafo(ModeloGuion(CONFIRMAR, responder("Cargué el comprobante 1.")), HerramientasERP(), InMemorySaver())
    grafo.invoke(entrada_turno("Confirmá la carga del 1", USUARIO), _config())
    grafo.invoke(Command(resume={"aprobada": True, "aprobador": "marta.gomez"}), _config())
    comprobante = sistema.consultar_comprobante(1)
    assert comprobante["estado"] == "cargada" and comprobante["articulo_erp"] == "ART-4410"
    assert comprobante["auditoria"][0]["usuario"] == "ana.perez"
    assert _final(grafo, _config()) == "Cargué el comprobante 1."


def test_rechazada_no_ejecuta_y_lo_informa():
    herramientas = HerramientasERP()
    modelo = ModeloGuion(CONFIRMAR, responder())
    grafo = construir_grafo(modelo, herramientas, InMemorySaver())
    grafo.invoke(entrada_turno("Confirmá la carga del 1", USUARIO), _config())
    grafo.invoke(Command(resume={"aprobada": False, "aprobador": "marta.gomez", "motivo": "falta el remito"}), _config())
    assert "confirmar_carga" not in herramientas.ejecutadas
    assert sistema.consultar_comprobante(1)["estado"] == "pendiente_carga"
    final = _final(grafo, _config())
    assert "No ejecuté" in final and "marta.gomez" in final and "falta el remito" in final
    assert modelo.llamadas == 1  # el rechazo no vuelve a llamar al modelo


def test_el_usuario_lo_pone_la_sesion_no_el_modelo():
    intento = herramienta("confirmar_carga", comprobante_id=1, articulo_erp="ART-4410", usuario="gerente.falso")
    grafo = construir_grafo(ModeloGuion(intento, responder()), HerramientasERP(), InMemorySaver())
    resultado = grafo.invoke(entrada_turno("Confirmá la carga del 1", USUARIO), _config())
    assert resultado["__interrupt__"][0].value["parametros"]["usuario"] == "ana.perez"


def test_el_bucle_termina_al_llegar_al_maximo_de_pasos():
    modelo = ModeloGuion(herramienta("buscar_comprobantes"))  # nunca decide responder
    grafo = construir_grafo(modelo, HerramientasERP(), InMemorySaver())
    grafo.invoke(entrada_turno("Revisá todo", USUARIO), _config(max_pasos=3))
    assert modelo.llamadas == 3
    final = _final(grafo, _config())
    assert "máximo de 3 pasos" in final and "No ejecuté ninguna acción" in final


def test_cada_turno_reinicia_los_pasos_y_conserva_el_historial():
    modelo = ModeloGuion(responder("Primera respuesta del agente."), responder("Segunda respuesta del agente."))
    grafo = construir_grafo(modelo, HerramientasERP(), InMemorySaver())
    grafo.invoke(entrada_turno("primera pregunta", USUARIO), _config())
    grafo.invoke(entrada_turno("segunda pregunta", USUARIO), _config())
    valores = grafo.get_state(_config()).values
    assert valores["pasos"] == 1
    assert [m["rol"] for m in valores["mensajes"]] == ["usuario", "agente", "usuario", "agente"]


def test_herramienta_fuera_del_catalogo_se_reintenta():
    modelo = ModeloGuion(herramienta("borrar_todo"), herramienta("buscar_comprobantes"), responder())
    grafo = construir_grafo(modelo, HerramientasERP(), InMemorySaver())
    grafo.invoke(entrada_turno("hola, ¿qué hay?", USUARIO), _config())
    assert modelo.llamadas == 3  # 1 inválida + su reintento + responder
    assert grafo.get_state(_config()).values["pasos"] == 2


def test_la_aprobacion_se_retoma_desde_otro_proceso_con_el_mismo_thread(tmp_path):
    ruta = tmp_path / "checkpoints.sqlite"
    with sqlite3.connect(ruta, check_same_thread=False) as conexion:
        grafo = construir_grafo(ModeloGuion(CONFIRMAR, responder("Comprobante cargado.")), HerramientasERP(), SqliteSaver(conexion))
        grafo.invoke(entrada_turno("Confirmá la carga del 1", USUARIO), _config(thread="conv-3"))
    # "Otro proceso": conexión, checkpointer y grafo nuevos; solo se comparte el archivo y el thread_id.
    with sqlite3.connect(ruta, check_same_thread=False) as conexion:
        grafo = construir_grafo(ModeloGuion(responder("Comprobante cargado.")), HerramientasERP(), SqliteSaver(conexion))
        assert grafo.get_state(_config(thread="conv-3")).next == ("pedir_aprobacion",)
        assert not grafo.get_state(_config(thread="otro")).values
        grafo.invoke(Command(resume={"aprobada": True, "aprobador": "marta.gomez"}), _config(thread="conv-3"))
        assert _final(grafo, _config(thread="conv-3")) == "Comprobante cargado."
    assert sistema.consultar_comprobante(1)["estado"] == "cargada"


def test_el_erp_rechaza_confirmar_una_factura_bloqueada():
    with pytest.raises(sistema.ErrorERP, match="bloqueado"):
        sistema.confirmar_carga(4, "ART-4401", "ana.perez")


def test_la_auditoria_no_se_puede_modificar():
    sistema.confirmar_carga(1, "ART-4410", "ana.perez")
    with sqlite3.connect(sistema.ruta_base()) as con, pytest.raises(sqlite3.IntegrityError):
        con.execute("UPDATE auditoria SET usuario = 'otro'")


def test_servidor_mcp_lista_las_herramientas_y_llama_una(legacy):
    """Desde la PE5 el servidor MCP llega al ERP por HTTP a través del adaptador: mismo contrato."""
    from src.mcp_erp.conexion import listar_herramientas, llamar_herramienta

    herramientas = {h.nombre: h for h in listar_herramientas()}
    assert set(herramientas) == {
        "buscar_comprobantes", "consultar_comprobante", "consultar_auditoria", "confirmar_carga", "anular_comprobante",
    }
    for h in herramientas.values():
        assert h.descripcion.startswith(("LECTURA", "ESCRITURA"))
    assert {n for n, h in herramientas.items() if not h.solo_lectura} == {"confirmar_carga", "anular_comprobante"}
    auditoria = llamar_herramienta("consultar_auditoria", {"comprobante_id": 6})
    assert auditoria.ok and auditoria.contenido["eventos"][0]["usuario"] == "ana.perez"
    assert herramientas["confirmar_carga"].parametros["properties"]["articulo_erp"]["pattern"] == r"^ART-\d{4}$"
    resultado = llamar_herramienta("buscar_comprobantes", {"estado": "bloqueada"})
    assert resultado.ok and [c["id"] for c in resultado.contenido] == [4]
    error = llamar_herramienta("confirmar_carga", {"comprobante_id": 4, "articulo_erp": "ART-4401", "usuario": "ana.perez"})
    assert not error.ok and "bloqueado" in error.contenido


# --- Auditoría (consultar_auditoria) ---

def test_consultar_auditoria_dice_quien_hizo_que_y_cuando():
    assert sistema.consultar_auditoria(6)["eventos"] == [{
        "fecha_hora": "2026-11-03T09:40:00", "usuario": "ana.perez",
        "accion": "confirmar_carga", "detalle": "artículo ART-7150",
    }]
    assert sistema.consultar_auditoria(1)["eventos"] == []  # pendiente: nadie hizo nada todavía
    sistema.confirmar_carga(1, "ART-4410", "ana.perez")
    eventos = sistema.consultar_auditoria(1)["eventos"]
    assert [(e["usuario"], e["accion"]) for e in eventos] == [("ana.perez", "confirmar_carga")]
    with pytest.raises(sistema.ErrorERP, match="No existe"):
        sistema.consultar_auditoria(99)


def test_todo_comprobante_cargado_tiene_su_auditoria():
    """Los datos iniciales cumplen la regla del ERP: toda escritura queda auditada."""
    for comprobante in sistema.buscar_comprobantes(estado=sistema.Estado.CARGADA, limite=50):
        assert sistema.consultar_auditoria(comprobante["id"])["eventos"]


# --- Una escritura nueva no puede saltearse la aprobación ---

def test_toda_herramienta_del_servidor_declara_si_es_de_lectura():
    """Si alguien agrega una herramienta sin anotación, o con una descripción que no coincide, falla."""
    import asyncio

    from src.mcp_erp.servidor import mcp

    for t in asyncio.run(mcp.list_tools()):
        assert t.annotations is not None and t.annotations.readOnlyHint is not None, (
            f"{t.name} no declara readOnlyHint: el agente la va a tratar como escritura"
        )
        assert t.description.startswith("LECTURA" if t.annotations.readOnlyHint else "ESCRITURA"), t.name


def test_una_herramienta_sin_anotacion_cuenta_como_escritura():
    from mcp.types import Tool, ToolAnnotations

    from src.mcp_erp.conexion import es_solo_lectura

    esquema = {"type": "object", "properties": {}}
    assert not es_solo_lectura(Tool(name="nueva", inputSchema=esquema))
    assert not es_solo_lectura(Tool(name="nueva", inputSchema=esquema, annotations=ToolAnnotations()))
    assert es_solo_lectura(Tool(name="nueva", inputSchema=esquema, annotations=ToolAnnotations(readOnlyHint=True)))


def test_una_escritura_nueva_sin_declarar_pide_aprobacion():
    """El caso que motivó el cambio: una herramienta nueva que nadie clasificó no se ejecuta sola."""

    class ConNueva(HerramientasERP):
        def catalogo(self):
            return super().catalogo() + [Herramienta("transferir_pago", "nueva, sin clasificar", {})]

    herramientas = ConNueva()
    grafo = construir_grafo(ModeloGuion(herramienta("transferir_pago", comprobante_id=1)), herramientas, InMemorySaver())
    grafo.invoke(entrada_turno("Transferí el pago del comprobante 1", USUARIO), _config())
    assert grafo.get_state(_config()).next == ("pedir_aprobacion",)
    assert "transferir_pago" not in herramientas.ejecutadas
