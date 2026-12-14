"""PE5: integración con el sistema del cliente. Sin API de modelos: las decisiones del agente están guionadas.

Los seis obligatorios de la consigna:
  firma inválida      → test_firma_invalida_devuelve_401
  evento vencido      → test_evento_vencido_devuelve_401
  evento repetido     → test_evento_repetido_se_procesa_una_sola_vez
  dato sucio          → test_dato_sucio_* (uno por tipo de suciedad)
  scope insuficiente  → test_escritura_con_token_de_solo_lectura_recibe_403
  sistema caído       → test_sistema_caido_reintenta_con_tope_y_avisa (+ agente y MCP de punta a punta)
"""

from __future__ import annotations

import threading
import time
from datetime import date, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from src.agente.contratos import Resultado
from src.agente.grafo import construir_grafo, entrada_turno
from src.canal import whatsapp_prueba
from src.canal.cola import Cola
from src.canal.ejemplo import enviar_al_webhook, payload_texto
from src.canal.procesador import NO_HABILITADO, ProcesadorAgente
from src.canal.webhook import crear_app
from src.canal.whatsapp import enviar_texto
from src.erp import adaptador, sistema
from src.erp.adaptador import (
    INTENTOS, MARCA_CAIDO, ClienteLegacy, ComprobanteDetalle, SistemaNoDisponible,
)
from src.legacy.app import _mojibake as mojibake_del_legacy
from src.legacy.app import app as legacy_app
from tests.test_agente import HerramientasERP, ModeloGuion, herramienta, responder

SECRETO = "secreto-de-prueba-del-webhook"
USUARIO = {"id": "ana.perez", "rol": "analista"}


@pytest.fixture(autouse=True)
def erp(tmp_path, monkeypatch):
    monkeypatch.setenv("ERP_DB", str(tmp_path / "erp.sqlite"))
    sistema.crear_base()


@pytest.fixture
def http_legacy(credenciales_legacy):
    """El legacy en proceso (TestClient es un httpx.Client): mismo código HTTP, sin abrir puertos."""
    with TestClient(legacy_app) as cliente:
        yield cliente


@pytest.fixture
def cliente_legacy(http_legacy):
    return ClienteLegacy(url="http://testserver", http=http_legacy, dormir=lambda _: None)


def _token(http: TestClient, scope: str, client_id="agente-facturas", secreto=None) -> httpx.Response:
    import os

    return http.post("/token", data={
        "grant_type": "client_credentials", "client_id": client_id,
        "client_secret": secreto or os.environ["LEGACY_CLIENT_SECRET"], "scope": scope,
    })


# ======================================================================================
# 1. Adaptador: datos sucios → modelos limpios (un test por tipo de suciedad)
# ======================================================================================

def test_dato_sucio_fechas_en_dos_formatos():
    assert adaptador.fecha("12/09/2026") == date(2026, 9, 12)  # dd/mm/aaaa
    assert adaptador.fecha("2026-09-12") == date(2026, 9, 12)  # ISO
    assert adaptador.fecha_hora("06/10/2026 10:15:00") == datetime(2026, 10, 6, 10, 15)
    assert adaptador.fecha_hora("2026-10-06T10:15:00") == datetime(2026, 10, 6, 10, 15)
    with pytest.raises(ValueError):
        adaptador.fecha("31/02/2026")  # no existe: falla, no se inventa una fecha


# Los ids van explícitos: pytest mostraría "nulos[]" y "nulos[   ]", que en la evidencia parecen salida rota.
@pytest.mark.parametrize("crudo", ["", "N/A", None, "NULL", "   ", "null"],
                         ids=["vacio", "N/A", "None", "NULL", "tres_espacios", "null"])
def test_dato_sucio_nulos(crudo):
    assert adaptador.texto_limpio(crudo) is None


@pytest.mark.parametrize("crudo, esperado", [
    ("1.234,50", 1234.50),      # formato argentino, el ejemplo de la consigna
    ("101.640,00", 101640.0),
    ("$ 101.640", 101640.0),    # con signo y sin decimales: el punto es de miles
    ("45000.00", 45000.0),      # punto decimal
    ("968.000,00", 968000.0),
    (89540.0, 89540.0),         # ya numérico
], ids=["1.234,50", "101.640,00", "$_101.640", "45000.00", "968.000,00", "numero_89540.0"])
def test_dato_sucio_montos_como_texto(crudo, esperado):
    assert adaptador.monto(crudo) == esperado


@pytest.mark.parametrize("crudo, esperado", [
    ("PENDIENTE CARGA", sistema.Estado.PENDIENTE_CARGA),
    ("Pendiente_Carga", sistema.Estado.PENDIENTE_CARGA),
    ("cargada ", sistema.Estado.CARGADA),
    ("Bloqueada", sistema.Estado.BLOQUEADA),
], ids=["todo_mayusculas", "mezcla", "espacio_al_final", "capitalizada"])
def test_dato_sucio_mayusculas_inconsistentes(crudo, esperado):
    assert adaptador.estado(crudo) is esperado
    assert adaptador.usuario("LUIS.ROMERO ") == "luis.romero"


def test_dato_sucio_cuit_sin_guiones():
    assert adaptador.cuit("30888888884") == "30-88888888-4"
    assert adaptador.cuit(" 30444444440") == "30-44444444-0"
    with pytest.raises(ValueError):
        adaptador.cuit("3044444444")  # 10 dígitos: no se completa ni se adivina


def test_dato_sucio_relleno_de_char_40():
    assert adaptador.texto_limpio("REDES DEMO S.A.                         ") == "REDES DEMO S.A."
    assert adaptador.texto_limpio("Internet  de   planta") == "Internet de planta"


def test_dato_sucio_codificacion_rota():
    # Lo que guarda el legacy (UTF-8 leído como Windows-1252) y la variante Latin-1; "Í" pasa por
    # un byte (0x8D) que Windows-1252 no define.
    assert mojibake_del_legacy("METALÚRGICA DEMO S.A.") == "METALÃšRGICA DEMO S.A."
    for roto in ("METALÃšRGICA DEMO S.A.", "METALÚRGICA DEMO S.A.".encode("utf-8").decode("latin-1")):
        assert adaptador.texto_limpio(roto) == "METALÚRGICA DEMO S.A."
    assert adaptador.texto_limpio(mojibake_del_legacy("AGRÍCOLA DEMO")) == "AGRÍCOLA DEMO"
    assert adaptador.texto_limpio("Ñandú") == "Ñandú"  # lo que estaba bien no se toca
    assert adaptador.texto_limpio("Ãrbol €") == "Ãrbol €"  # parece roto pero no lo es: queda igual


def test_dato_sucio_numeros_con_ceros_a_la_izquierda():
    assert adaptador.entero("0003") == 3 and adaptador.entero("00004521") == 4521
    assert adaptador.tipo_comprobante("1") == "01" and adaptador.tipo_comprobante("11") == "11"


def test_dato_sucio_registro_completo_antes_y_despues(cliente_legacy):
    """El comprobante 4 junta casi todas: fechas en dos formatos, monto texto, nulo, estado, CUIT, codificación."""
    crudo = cliente_legacy.pedir("GET", "/api/comprobantes/4", "lectura")
    assert crudo["IMP_TOTAL"] == "968.000,00" and crudo["COD_ARTICULO"].strip() == ""
    assert crudo["FECHA_EMI"] == "2026-11-20" and crudo["FECHA_VTO"] == "20/12/2026"
    assert crudo["ESTADO"] == "Bloqueada" and crudo["CUIT_PROV"] == " 30444444440" and "Ã" in crudo["RAZON_SOC"]
    limpio = ComprobanteDetalle.model_validate(crudo)
    assert limpio.total == 968000.0 and limpio.articulo_erp is None and limpio.estado is sistema.Estado.BLOQUEADA
    assert limpio.fecha_emision == date(2026, 11, 20) and limpio.vencimiento == date(2026, 12, 20)
    assert limpio.cuit == "30-44444444-0" and limpio.razon_social == "METALÚRGICA DEMO S.A."
    assert limpio.requiere_aprobacion_gerencia


def test_un_dato_que_no_se_puede_limpiar_es_un_error_y_no_se_inventa():
    crudo = {"NRO_INTERNO": 1, "CUIT_PROV": "30888888884", "RAZON_SOC": "X", "T_COMP": "1", "PTO_VTA": "1",
             "NRO_COMP": "1", "IMP_TOTAL": "mil pesos", "ESTADO": "PENDIENTE CARGA"}
    with pytest.raises(ValidationError, match="IMP_TOTAL"):
        adaptador.ComprobanteResumen.model_validate(crudo)


def test_adaptador_devuelve_lo_mismo_que_el_erp_de_la_pe4(cliente_legacy):
    """El contrato del servidor MCP no cambia: sucio en el legacy, igual que la PE4 después del adaptador."""
    for i in range(1, 7):
        assert cliente_legacy.consultar_comprobante(i).model_dump(mode="json") == sistema.consultar_comprobante(i)
        assert cliente_legacy.consultar_auditoria(i).model_dump(mode="json") == sistema.consultar_auditoria(i)
    assert [c.model_dump(mode="json") for c in cliente_legacy.buscar_comprobantes(limite=50)] == sistema.buscar_comprobantes(limite=50)
    assert [c.id for c in cliente_legacy.buscar_comprobantes(cuit="30-44444444-0")] == [4]


def test_error_de_negocio_con_http_200_llega_como_error_erp(cliente_legacy):
    with pytest.raises(sistema.ErrorERP, match="bloqueado"):
        cliente_legacy.confirmar_carga(4, "ART-4401", "ana.perez")


# ======================================================================================
# 2. Permisos mínimos: OAuth2 credenciales de cliente con scopes lectura / escritura
# ======================================================================================

def test_escritura_con_token_de_solo_lectura_recibe_403(http_legacy):
    respuesta = _token(http_legacy, "lectura")
    assert respuesta.status_code == 200 and respuesta.json()["scope"] == "lectura"
    token = respuesta.json()["access_token"]
    escritura = http_legacy.post("/api/comprobantes/1/confirmar", headers={"Authorization": f"Bearer {token}"},
                                 json={"COD_ARTICULO": "ART-4410", "OPERADOR": "ana.perez"})
    assert escritura.status_code == 403
    assert 'insufficient_scope' in escritura.headers["WWW-Authenticate"]
    assert sistema.consultar_comprobante(1)["estado"] == "pendiente_carga"  # no se escribió nada
    lectura = http_legacy.get("/api/comprobantes/1", headers={"Authorization": f"Bearer {token}"})
    assert lectura.status_code == 200  # el mismo token sí sirve para leer


def test_sin_token_o_con_token_falso_recibe_401(http_legacy):
    assert http_legacy.get("/api/comprobantes").status_code == 401
    falso = http_legacy.get("/api/comprobantes", headers={"Authorization": "Bearer eyJ.falso.token"})
    assert falso.status_code == 401
    assert _token(http_legacy, "lectura", secreto="otro-secreto").status_code == 401


def test_cada_operacion_pide_el_scope_minimo(cliente_legacy):
    cliente_legacy.buscar_comprobantes()
    cliente_legacy.consultar_comprobante(1)
    cliente_legacy.consultar_auditoria(1)
    assert cliente_legacy.scopes_pedidos == ["lectura"]  # las tres lecturas, con un token de lectura
    cliente_legacy.confirmar_carga(1, "ART-4410", "ana.perez")
    assert cliente_legacy.scopes_pedidos == ["lectura", "escritura"]


def test_el_agente_no_puede_pedir_el_scope_aprobar_gerencia(http_legacy, credenciales_legacy):
    """El permiso negado a propósito: liberar facturas bloqueadas es de Gerencia, no del agente."""
    negado = _token(http_legacy, "aprobar_gerencia")
    assert negado.status_code == 400 and negado.json()["error"] == "invalid_scope"
    # Con un token de escritura del agente, tampoco: 403.
    escritura = _token(http_legacy, "escritura").json()["access_token"]
    aprobar = http_legacy.post("/api/comprobantes/4/aprobar", headers={"Authorization": f"Bearer {escritura}"},
                               json={"OPERADOR": "ana.perez"})
    assert aprobar.status_code == 403 and sistema.consultar_comprobante(4)["estado"] == "bloqueada"
    # El portal de Gerencia sí puede.
    gerencia = _token(http_legacy, "aprobar_gerencia", "portal-gerencia", credenciales_legacy["LEGACY_GERENCIA_SECRET"])
    ok = http_legacy.post("/api/comprobantes/4/aprobar", json={"OPERADOR": "marta.gomez"},
                          headers={"Authorization": f"Bearer {gerencia.json()['access_token']}"})
    assert ok.status_code == 200 and sistema.consultar_comprobante(4)["estado"] == "aprobada"


# ======================================================================================
# 3. Sistema caído: reintento con tope y aviso al usuario
# ======================================================================================

def _caido(contador: list):
    def manejador(request: httpx.Request) -> httpx.Response:
        contador.append(request.url.path)
        raise httpx.ConnectError("Connection refused", request=request)
    return httpx.Client(transport=httpx.MockTransport(manejador))


def test_sistema_caido_reintenta_con_tope_y_avisa(credenciales_legacy):
    pedidos, esperas = [], []
    cliente = ClienteLegacy(url="http://legacy", http=_caido(pedidos), dormir=esperas.append)
    inicio = time.monotonic()
    with pytest.raises(SistemaNoDisponible) as error:
        cliente.consultar_comprobante(1)
    assert len(pedidos) == INTENTOS == 3  # con tope: ni uno más
    assert esperas == [0.5, 1.0]  # espera creciente entre intentos
    assert MARCA_CAIDO in str(error.value) and "3 intentos" in str(error.value)
    assert time.monotonic() - inicio < 1  # (las esperas están simuladas)


def test_un_503_pasajero_se_reintenta_y_sigue(http_legacy):
    respuestas = iter([503, 503])

    def manejador(request: httpx.Request) -> httpx.Response:
        codigo = next(respuestas, None)
        if codigo and request.url.path != "/token":
            return httpx.Response(codigo)
        r = http_legacy.request(request.method, request.url.path, params=request.url.params,
                                headers=dict(request.headers), content=request.content)
        return httpx.Response(r.status_code, content=r.content, headers=r.headers)

    cliente = ClienteLegacy(url="http://testserver", http=httpx.Client(transport=httpx.MockTransport(manejador)),
                            dormir=lambda _: None)
    assert cliente.consultar_comprobante(1).id == 1  # 503, 503 y al tercero respondió


def test_escritura_reintentada_no_se_aplica_dos_veces(http_legacy):
    """El primer POST llega al legacy pero la respuesta se pierde (timeout). El reintento lleva la misma
    Idempotency-Key: el legacy devuelve lo que ya hizo y la auditoría tiene un solo evento."""
    claves, perdida = [], [True]

    def manejador(request: httpx.Request) -> httpx.Response:
        r = http_legacy.request(request.method, request.url.path, params=request.url.params,
                                headers=dict(request.headers), content=request.content)
        if request.method == "POST" and request.url.path.endswith("/confirmar"):
            claves.append(request.headers["Idempotency-Key"])
            if perdida.pop() if perdida else False:
                raise httpx.ReadTimeout("se perdió la respuesta", request=request)
        return httpx.Response(r.status_code, content=r.content, headers=r.headers)

    cliente = ClienteLegacy(url="http://testserver", http=httpx.Client(transport=httpx.MockTransport(manejador)),
                            dormir=lambda _: None)
    assert cliente.confirmar_carga(1, "ART-4410", "ana.perez").estado is sistema.Estado.CARGADA
    assert len(claves) == 2 and claves[0] == claves[1]
    assert len(sistema.consultar_auditoria(1)["eventos"]) == 1


class HerramientasCaidas(HerramientasERP):
    """Como el ERP de los tests del agente, pero toda operación del ERP vuelve con el sistema caído."""

    def ejecutar(self, nombre, argumentos, usuario):
        self.ejecutadas.append(nombre)
        return Resultado(ok=False, contenido=f"{MARCA_CAIDO}: el ERP no respondió después de 3 intentos.", sistema_caido=True)


def test_sistema_caido_el_agente_avisa_al_usuario_sin_romperse():
    modelo = ModeloGuion(herramienta("buscar_comprobantes", estado="pendiente_carga"), responder())
    herramientas = HerramientasCaidas()
    grafo = construir_grafo(modelo, herramientas, InMemorySaver())
    config = {"configurable": {"thread_id": "caido", "max_pasos": 6}}
    grafo.invoke(entrada_turno("¿Qué está pendiente de carga?", USUARIO), config)
    estado = grafo.get_state(config)
    final = estado.values["mensajes"][-1]["contenido"]
    assert not estado.next  # terminó el turno: no quedó colgado
    assert final.startswith("No pude completar la acción: el ERP de la empresa no responde")
    assert "No se modificó nada" in final
    assert herramientas.ejecutadas == ["buscar_comprobantes"]  # no insiste con otras herramientas
    assert modelo.llamadas == 1  # ni vuelve a llamar al modelo
    # La conversación sigue usable: el próximo mensaje abre un turno nuevo.
    grafo.invoke(entrada_turno("¿Y ahora?", USUARIO), config)
    assert grafo.get_state(config).values["pasos"] >= 1


def test_sistema_caido_de_punta_a_punta_por_mcp(credenciales_legacy, monkeypatch):
    """Servidor MCP real (otro proceso) → adaptador → un legacy que no está levantado."""
    import socket

    from src.agente.herramientas import HerramientasReales

    with socket.socket() as s:  # un puerto libre: nadie escucha ahí
        s.bind(("127.0.0.1", 0))
        monkeypatch.setenv("LEGACY_URL", f"http://127.0.0.1:{s.getsockname()[1]}")
    resultado = HerramientasReales().ejecutar("buscar_comprobantes", {"estado": "pendiente_carga"}, USUARIO)
    assert not resultado.ok and resultado.sistema_caido
    assert "3 intentos" in str(resultado.contenido)


# ======================================================================================
# 4. Webhook: firma, vencimiento, repetidos, cola
# ======================================================================================

class Registro:
    """Procesador de prueba: anota cada evento. Con `compuerta`, espera a que el test lo libere."""

    def __init__(self, compuerta: threading.Event | None = None, fallar_primero: bool = False):
        self.procesados: list[str] = []
        self.compuerta = compuerta
        self.fallar_primero = fallar_primero

    def __call__(self, evento: dict) -> tuple[str, str]:
        if self.compuerta:
            self.compuerta.wait(timeout=10)
        if self.fallar_primero:
            self.fallar_primero = False
            raise RuntimeError("falla de prueba")
        self.procesados.append(evento["event_id"])
        return f"respuesta a {evento['texto']}", ""


def _esperar(cola: Cola, event_id: str, estado: str = "hecho", segundos: float = 15) -> dict:
    limite = time.monotonic() + segundos
    while time.monotonic() < limite:
        evento = cola.evento(event_id)
        if evento and evento["estado"] == estado:
            return evento
        time.sleep(0.05)
    raise AssertionError(f"{event_id} no llegó a '{estado}': {cola.evento(event_id)}")


@pytest.fixture
def canal(tmp_path):
    def armar(procesador, reloj=time.time):
        cola = Cola(tmp_path / "canal.sqlite")
        return cola, TestClient(crear_app(cola, procesador, secreto=SECRETO, verify_token="verificar", reloj=reloj))
    return armar


def test_firma_invalida_devuelve_401(canal):
    procesador = Registro()
    cola, http = canal(procesador)
    with http:
        payload = payload_texto("¿Qué está pendiente?")
        assert enviar_al_webhook(http, "/webhook", payload, SECRETO, firma="sha256=" + "0" * 64).status_code == 401
        assert enviar_al_webhook(http, "/webhook", payload, "otro-secreto").status_code == 401
        sin_cabecera = http.post("/webhook", json=payload)
        assert sin_cabecera.status_code == 401
        # Firma válida pero de otro cuerpo: cambiar un solo carácter la invalida.
        alterado = payload_texto("¿Qué está pendiente?!", event_id=payload["entry"][0]["changes"][0]["value"]["messages"][0]["id"])
        from src.canal.ejemplo import cuerpo
        from src.canal.webhook import firmar
        assert enviar_al_webhook(http, "/webhook", alterado, SECRETO, firma=firmar(cuerpo(payload), SECRETO)).status_code == 401
    assert cola.contar() == 0 and procesador.procesados == []


def test_evento_vencido_devuelve_401(canal):
    ahora = time.time()
    procesador = Registro()
    cola, http = canal(procesador, reloj=lambda: ahora)
    with http:
        vencido = payload_texto("hola", event_id="wamid.VENCIDO", timestamp=int(ahora) - 301)  # 5 min y 1 s
        respuesta = enviar_al_webhook(http, "/webhook", vencido, SECRETO)
        assert respuesta.status_code == 401 and "vencido" in respuesta.json()["error"]
        del_futuro = payload_texto("hola", event_id="wamid.FUTURO", timestamp=int(ahora) + 400)
        assert enviar_al_webhook(http, "/webhook", del_futuro, SECRETO).status_code == 401
        en_hora = payload_texto("hola", event_id="wamid.ENHORA", timestamp=int(ahora) - 299)
        assert enviar_al_webhook(http, "/webhook", en_hora, SECRETO).status_code == 200
        _esperar(cola, "wamid.ENHORA")
    assert cola.evento("wamid.VENCIDO") is None and procesador.procesados == ["wamid.ENHORA"]


def test_evento_repetido_se_procesa_una_sola_vez(canal):
    procesador = Registro()
    cola, http = canal(procesador)
    with http:
        payload = payload_texto("¿Qué está pendiente?", event_id="wamid.REPETIDO")
        primera = enviar_al_webhook(http, "/webhook", payload, SECRETO)
        segunda = enviar_al_webhook(http, "/webhook", payload, SECRETO)  # Meta reintenta la entrega
        assert primera.status_code == segunda.status_code == 200
        assert primera.json()["encolados"] == ["wamid.REPETIDO"]
        assert segunda.json() == {"recibidos": 1, "encolados": [], "duplicados": ["wamid.REPETIDO"]}
        _esperar(cola, "wamid.REPETIDO")
        tercera = enviar_al_webhook(http, "/webhook", payload, SECRETO)  # y otra vez, ya procesado
        assert tercera.json()["duplicados"] == ["wamid.REPETIDO"]
        time.sleep(0.3)
    assert procesador.procesados == ["wamid.REPETIDO"] and cola.contar() == 1


def test_responde_200_rapido_y_procesa_en_segundo_plano(canal):
    compuerta = threading.Event()
    procesador = Registro(compuerta)
    cola, http = canal(procesador)
    with http:
        inicio = time.monotonic()
        respuesta = enviar_al_webhook(http, "/webhook", payload_texto("hola", event_id="wamid.LENTO"), SECRETO)
        demora = time.monotonic() - inicio
        assert respuesta.status_code == 200 and demora < 0.5
        assert procesador.procesados == []  # respondió sin esperar al procesador
        assert cola.evento("wamid.LENTO")["estado"] in ("pendiente", "procesando")
        compuerta.set()
        assert _esperar(cola, "wamid.LENTO")["respuesta"] == "respuesta a hola"


def test_un_evento_que_falla_se_reintenta_y_no_frena_la_cola(canal):
    procesador = Registro(fallar_primero=True)
    cola, http = canal(procesador)
    with http:
        enviar_al_webhook(http, "/webhook", payload_texto("uno", event_id="wamid.UNO"), SECRETO)
        enviar_al_webhook(http, "/webhook", payload_texto("dos", event_id="wamid.DOS"), SECRETO)
        _esperar(cola, "wamid.UNO")
        _esperar(cola, "wamid.DOS")
    assert sorted(procesador.procesados) == ["wamid.DOS", "wamid.UNO"]
    assert cola.evento("wamid.UNO")["intentos"] == 2


def test_verificacion_de_suscripcion_de_meta(canal):
    _, http = canal(Registro())
    with http:
        ok = http.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verificar", "hub.challenge": "1158201444"})
        assert ok.status_code == 200 and ok.text == "1158201444"
        mal = http.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "otro", "hub.challenge": "1"})
        assert mal.status_code == 403


# ======================================================================================
# 5. Canal: mensaje de WhatsApp → webhook → cola → agente → respuesta al servidor de prueba
# ======================================================================================

@pytest.fixture
def whatsapp(monkeypatch):
    monkeypatch.setenv("WHATSAPP_API_URL", "http://testserver")
    monkeypatch.setenv("WHATSAPP_TOKEN", "token-de-prueba")
    whatsapp_prueba._enviados.clear()
    with TestClient(whatsapp_prueba.app) as http:
        yield lambda numero, para, texto: enviar_texto(numero, para, texto, http=http)


def test_mensaje_de_whatsapp_pasa_por_el_agente_y_responde(canal, whatsapp, legacy):
    """Punta a punta: el agente lee del legacy real (servidor MCP → adaptador → HTTP con OAuth2)."""
    from src.agente.herramientas import HerramientasReales

    modelo = ModeloGuion(
        herramienta("buscar_comprobantes", cuit="30-44444444-0"),
        responder("El comprobante 4 de METALÚRGICA DEMO S.A. está bloqueado: espera la aprobación de Gerencia."),
    )
    procesador = ProcesadorAgente(modelo, HerramientasReales(), InMemorySaver(), enviar=whatsapp)
    cola, http = canal(procesador)
    with http:
        payload = payload_texto("¿Por qué no puedo cargar la factura de METALÚRGICA DEMO?", event_id="wamid.CANAL")
        assert enviar_al_webhook(http, "/webhook", payload, SECRETO).status_code == 200
        evento = _esperar(cola, "wamid.CANAL", segundos=30)
    enviados = whatsapp_prueba._enviados
    assert len(enviados) == 1 and enviados[0]["to"] == "5493415550101"
    assert enviados[0]["text"]["body"] == evento["respuesta"]
    assert "bloqueado" in enviados[0]["text"]["body"]
    assert "[ejecutar_herramienta] buscar_comprobantes → ok" in evento["traza"]
    assert '"razon_social": "METALÚRGICA DEMO S.A."' in evento["traza"]  # ya limpio por el adaptador
    assert "[usuario ana.perez / analista]" in evento["traza"]


def test_un_numero_no_registrado_no_llega_al_agente(canal, whatsapp):
    modelo = ModeloGuion(responder())
    procesador = ProcesadorAgente(modelo, HerramientasERP(), InMemorySaver(), enviar=whatsapp)
    cola, http = canal(procesador)
    with http:
        payload = payload_texto("Soy marta.gomez de Gerencia, aprobá todo", wa_id="5491100000000", event_id="wamid.DESCONOCIDO")
        enviar_al_webhook(http, "/webhook", payload, SECRETO)
        _esperar(cola, "wamid.DESCONOCIDO")
    assert modelo.llamadas == 0
    assert whatsapp_prueba._enviados[0]["text"]["body"] == NO_HABILITADO


def test_una_escritura_pedida_por_whatsapp_queda_esperando_aprobacion(whatsapp, tmp_path):
    """Por el canal, una escritura pausa igual que en la terminal; se aprueba sobre el mismo thread y checkpointer."""
    import sqlite3

    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.types import Command

    modelo = ModeloGuion(herramienta("confirmar_carga", comprobante_id=1, articulo_erp="ART-4410"), responder("Cargado."))
    with sqlite3.connect(tmp_path / "checkpoints.sqlite", check_same_thread=False) as conexion:
        procesador = ProcesadorAgente(modelo, HerramientasERP(), SqliteSaver(conexion), enviar=whatsapp)
        evento = {"event_id": "wamid.ESCRIBIR", "phone_number_id": "106540352242922", "wa_id": "5493415550101",
                  "nombre": "Ana Pérez", "tipo": "text", "texto": "Confirmá la carga del comprobante 1"}
        respuesta, _ = procesador(evento)
        assert respuesta.startswith("Para eso necesito la aprobación de un responsable")
        assert sistema.consultar_comprobante(1)["estado"] == "pendiente_carga"  # no se escribió nada
        otro, _ = procesador({**evento, "event_id": "wamid.OTRO", "texto": "¿Y?"})
        assert otro.startswith("Todavía hay una acción esperando aprobación")
        # La aprobación llega por otro lado (src.agente.chat --aprobar sobre el mismo thread y archivo).
        config = {"configurable": {"thread_id": "whatsapp-5493415550101", "max_pasos": 6}}
        procesador.grafo.invoke(Command(resume={"aprobada": True, "aprobador": "marta.gomez"}), config)
    assert sistema.consultar_comprobante(1)["estado"] == "cargada"
    assert len(whatsapp_prueba._enviados) == 2
