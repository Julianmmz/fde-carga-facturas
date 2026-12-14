"""Adaptador del legacy (Tango Gestión simulado, src/legacy/app.py) a modelos Pydantic limpios.

El servidor MCP llama a estas funciones con la misma firma y la misma forma de respuesta que
tenía src/erp/sistema.py en la PE4: el contrato de las herramientas no cambia.

Tres responsabilidades:
1. Normalizar los datos sucios del legacy (un BeforeValidator por tipo de suciedad, ver abajo).
2. Autenticarse con OAuth2 (credenciales de cliente) pidiendo el scope mínimo de cada operación:
   `lectura` para leer, `escritura` para escribir. Nunca pide `aprobar_gerencia`.
3. Resistir un legacy caído: reintenta con tope (INTENTOS, con espera creciente) y, si no hay
   caso, levanta SistemaNoDisponible, que el agente convierte en un aviso al usuario.

Configuración: LEGACY_URL, LEGACY_CLIENT_ID (agente-facturas) y LEGACY_CLIENT_SECRET.

Uso: python -m src.erp.adaptador --antes-despues 4   (crudo del legacy y modelo limpio)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import time
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Callable

import httpx
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, computed_field

from src.erp.sistema import UMBRAL_GERENCIA, ErrorERP, Estado

log = logging.getLogger("adaptador")

INTENTOS = 3  # tope de intentos por operación
ESPERAS = (0.5, 1.0)  # segundos antes del 2.º y 3.º intento
ESPERA_MAXIMA = 5.0  # un Retry-After más largo que esto no se espera: cuenta como caído
TIMEOUT = httpx.Timeout(5.0, connect=2.0)
REINTENTABLES = {429, 502, 503, 504}

# El agente reconoce este texto en el error de la herramienta (viaja por MCP como texto) y responde
# sin volver a llamar al modelo: ver src/agente/herramientas.py.
MARCA_CAIDO = "ERP_NO_DISPONIBLE"


class SistemaNoDisponible(ErrorERP):
    """El legacy no respondió después de INTENTOS intentos."""


# --- Normalizadores: uno por tipo de suciedad ---

NULOS = {"", "N/A", "NA", "NULL", "NONE", "-", "S/D"}


def es_nulo(valor: Any) -> bool:
    """Suciedad 1, nulos: None, "", "N/A", "NULL", "   "…"""
    return valor is None or (isinstance(valor, str) and valor.strip().upper() in NULOS)


def a_nulo(valor: Any) -> Any:
    return None if es_nulo(valor) else valor


def reparar_codificacion(texto: str) -> str:
    """Suciedad 2, codificación: "METALÃšRGICA" es UTF-8 leído como Windows-1252 (o Latin-1).
    Si no se puede revertir (no era ese el problema), queda como estaba."""
    if "Ã" not in texto and "Â" not in texto:
        return texto
    try:
        return bytes(_byte_original(c) for c in texto).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return texto


def _byte_original(c: str) -> int:
    """El byte que leyó Windows-1252 para mostrar `c`; si no lo tiene, el de Latin-1."""
    try:
        return c.encode("cp1252")[0]
    except UnicodeEncodeError:
        return ord(c) if ord(c) < 256 else -1  # -1: bytes() levanta ValueError, no era mojibake


def texto_limpio(valor: Any) -> str | None:
    """Suciedad 3, relleno: CHAR(40) con espacios a la derecha y espacios dobles en el medio."""
    if es_nulo(valor):
        return None
    return re.sub(r"\s+", " ", reparar_codificacion(str(valor))).strip()


def fecha(valor: Any) -> date | None:
    """Suciedad 4, fechas en dos formatos: "12/09/2026" (dd/mm/aaaa) y "2026-09-12" (ISO)."""
    if es_nulo(valor) or isinstance(valor, date):
        return a_nulo(valor)
    texto = str(valor).strip()
    for formato in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            pass
    raise ValueError(f"fecha con formato desconocido: {valor!r}")


def fecha_hora(valor: Any) -> datetime:
    texto = str(valor).strip()
    for formato in ("%Y-%m-%dT%H:%M:%S", "%d/%m/%Y %H:%M:%S"):
        try:
            return datetime.strptime(texto, formato)
        except ValueError:
            pass
    raise ValueError(f"fecha y hora con formato desconocido: {valor!r}")


def monto(valor: Any) -> float:
    """Suciedad 5, montos como texto: "1.234,50", "$ 101.640", "45000.00" o un número.

    Regla: si hay coma, es el decimal y los puntos son miles. Si no hay coma, un punto seguido de
    exactamente 3 dígitos es separador de miles ("101.640" son cien mil); si no, es decimal
    ("45000.00"). Es ambiguo en el caso "1.234" con decimales de 3 cifras, que el legacy no usa.
    """
    if isinstance(valor, (int, float)):
        return float(valor)
    if es_nulo(valor):
        raise ValueError("monto vacío")
    texto = str(valor).replace("$", "").replace(" ", "").strip()
    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", texto):
        texto = texto.replace(".", "")
    return float(texto)


def estado(valor: Any) -> Estado:
    """Suciedad 6, mayúsculas inconsistentes: "PENDIENTE CARGA", "Pendiente_Carga", "cargada "."""
    return Estado(re.sub(r"[\s_]+", "_", str(valor).strip().lower()))


def usuario(valor: Any) -> str:
    """También mayúsculas: el legacy guarda el operador como "LUIS.ROMERO"."""
    return str(valor).strip().lower()


def cuit(valor: Any) -> str:
    """Suciedad 7, CUIT sin guiones o con espacios: "30888888884" → "30-88888888-4"."""
    digitos = re.sub(r"\D", "", str(valor))
    if len(digitos) != 11:
        raise ValueError(f"CUIT sin 11 dígitos: {valor!r}")
    return f"{digitos[:2]}-{digitos[2:10]}-{digitos[10]}"


def entero(valor: Any) -> int:
    """Suciedad 8, números como texto con ceros a la izquierda: "0003", "00004521"."""
    return int(str(valor).strip())


def tipo_comprobante(valor: Any) -> str:
    """El código AFIP del tipo va con dos dígitos: el legacy manda "1" por "01"."""
    return f"{int(str(valor).strip()):02d}"


Texto = Annotated[str, BeforeValidator(texto_limpio)]
TextoOpcional = Annotated[str | None, BeforeValidator(texto_limpio)]
Fecha = Annotated[date, BeforeValidator(fecha)]
FechaHora = Annotated[datetime, BeforeValidator(fecha_hora)]
Monto = Annotated[float, BeforeValidator(monto)]
EstadoLimpio = Annotated[Estado, BeforeValidator(estado)]
Usuario = Annotated[str, BeforeValidator(usuario)]
Cuit = Annotated[str, BeforeValidator(cuit), Field(pattern=r"^\d{2}-\d{8}-\d$")]
Entero = Annotated[int, BeforeValidator(entero)]
TipoComprobante = Annotated[str, BeforeValidator(tipo_comprobante)]
# El pattern va en el tipo interno: sobre el opcional entero, Pydantic intenta aplicarlo también a None.
Articulo = Annotated[Annotated[str, Field(pattern=r"^ART-\d{4}$")] | None, BeforeValidator(texto_limpio)]


# --- Modelos limpios: los nombres son los del contrato de la PE4; el alias, la columna del legacy ---

class Legacy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class ComprobanteResumen(Legacy):
    id: Entero = Field(validation_alias="NRO_INTERNO")
    cuit: Cuit = Field(validation_alias="CUIT_PROV")
    razon_social: Texto = Field(validation_alias="RAZON_SOC")
    tipo_comprobante: TipoComprobante = Field(validation_alias="T_COMP")
    punto_venta: Entero = Field(validation_alias="PTO_VTA")
    numero: Entero = Field(validation_alias="NRO_COMP")
    total: Monto = Field(validation_alias="IMP_TOTAL")
    estado: EstadoLimpio = Field(validation_alias="ESTADO")


class EventoAuditoria(Legacy):
    fecha_hora: FechaHora = Field(validation_alias="FECHA_HORA")
    usuario: Usuario = Field(validation_alias="OPERADOR")
    accion: Usuario = Field(validation_alias="OPERACION")
    detalle: Texto = Field(validation_alias="OBS")


class Comprobante(Legacy):
    id: Entero = Field(validation_alias="NRO_INTERNO")
    cuit: Cuit = Field(validation_alias="CUIT_PROV")
    razon_social: Texto = Field(validation_alias="RAZON_SOC")
    tipo_comprobante: TipoComprobante = Field(validation_alias="T_COMP")
    punto_venta: Entero = Field(validation_alias="PTO_VTA")
    numero: Entero = Field(validation_alias="NRO_COMP")
    fecha_emision: Fecha = Field(validation_alias="FECHA_EMI")
    vencimiento: Fecha = Field(validation_alias="FECHA_VTO")
    producto_servicio: Texto = Field(validation_alias="DESCRIPCION")
    total: Monto = Field(validation_alias="IMP_TOTAL")
    articulo_erp: Articulo = Field(validation_alias="COD_ARTICULO")
    estado: EstadoLimpio = Field(validation_alias="ESTADO")


class ComprobanteDetalle(Comprobante):
    auditoria: list[EventoAuditoria] = Field(validation_alias="AUDITORIA")

    @computed_field
    @property
    def requiere_aprobacion_gerencia(self) -> bool:
        return self.total > UMBRAL_GERENCIA


class Auditoria(Legacy):
    comprobante_id: Entero = Field(validation_alias="NRO_INTERNO")
    razon_social: Texto = Field(validation_alias="RAZON_SOC")
    estado: EstadoLimpio = Field(validation_alias="ESTADO")
    eventos: list[EventoAuditoria] = Field(validation_alias="MOVIMIENTOS")


# --- Cliente HTTP con OAuth2 y reintentos ---

class ClienteLegacy:
    def __init__(
        self,
        url: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        http: httpx.Client | None = None,
        dormir: Callable[[float], None] = time.sleep,
    ):
        self.url = (url or os.environ.get("LEGACY_URL", "http://127.0.0.1:8701")).rstrip("/")
        self.client_id = client_id or os.environ.get("LEGACY_CLIENT_ID", "agente-facturas")
        self.client_secret = client_secret or os.environ.get("LEGACY_CLIENT_SECRET")
        if not self.client_secret:
            raise ErrorERP("Falta LEGACY_CLIENT_SECRET: el agente no tiene credenciales para el ERP.")
        self.http = http or httpx.Client(timeout=TIMEOUT)
        self.dormir = dormir
        self._tokens: dict[str, tuple[str, float]] = {}  # scope → (token, vence)
        self.scopes_pedidos: list[str] = []  # para los tests: qué scope pidió cada operación

    def _token(self, scope: str) -> str:
        guardado = self._tokens.get(scope)
        if guardado and guardado[1] > time.time() + 10:
            return guardado[0]
        respuesta = self.http.post(f"{self.url}/token", data={
            "grant_type": "client_credentials", "client_id": self.client_id,
            "client_secret": self.client_secret, "scope": scope,
        })
        if respuesta.status_code in REINTENTABLES:
            respuesta.raise_for_status()  # lo toma el bucle de reintentos
        if respuesta.status_code != 200:
            raise ErrorERP(f"El ERP rechazó las credenciales del agente ({respuesta.status_code}): {respuesta.text}")
        datos = respuesta.json()
        self.scopes_pedidos.append(scope)
        self._tokens[scope] = (datos["access_token"], time.time() + datos["expires_in"])
        return datos["access_token"]

    def pedir(self, metodo: str, ruta: str, scope: str, **opciones) -> Any:
        """Un pedido al legacy con el scope indicado. Devuelve DATOS o levanta ErrorERP."""
        cabeceras = {}
        if metodo == "POST":
            # La misma clave en todos los reintentos: si el primero llegó y se perdió la respuesta,
            # el legacy devuelve lo que ya hizo en vez de cargar dos veces.
            cabeceras["Idempotency-Key"] = str(uuid.uuid4())
        ultimo_error = ""
        for intento in range(1, INTENTOS + 1):
            if intento > 1:
                self.dormir(ESPERAS[min(intento - 2, len(ESPERAS) - 1)])
            try:
                cabeceras["Authorization"] = f"Bearer {self._token(scope)}"
                respuesta = self.http.request(metodo, f"{self.url}{ruta}", headers=cabeceras, **opciones)
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                ultimo_error = f"{type(exc).__name__}: {exc}"
                log.warning("legacy %s %s intento %d/%d: %s", metodo, ruta, intento, INTENTOS, ultimo_error)
                continue
            if respuesta.status_code == 401 and intento < INTENTOS:
                self._tokens.pop(scope, None)  # token vencido o revocado: se pide otro
                ultimo_error = "401 token rechazado"
                continue
            if respuesta.status_code in REINTENTABLES:
                ultimo_error = f"HTTP {respuesta.status_code}"
                espera = float(respuesta.headers.get("Retry-After", 0) or 0)
                log.warning("legacy %s %s intento %d/%d: %s", metodo, ruta, intento, INTENTOS, ultimo_error)
                if espera > ESPERA_MAXIMA:
                    break
                if espera and intento < INTENTOS:
                    self.dormir(espera)
                continue
            if respuesta.status_code == 403:
                raise ErrorERP(f"El ERP negó el permiso: el agente no tiene el scope '{scope}' para esta operación.")
            if respuesta.status_code >= 400:
                raise ErrorERP(f"El ERP respondió {respuesta.status_code}: {respuesta.text[:200]}")
            cuerpo = respuesta.json()
            if cuerpo.get("RESULTADO") != "OK":  # error de negocio, que el legacy manda con HTTP 200
                raise ErrorERP(cuerpo.get("MENSAJE") or "El ERP devolvió un error sin mensaje.")
            return cuerpo["DATOS"]
        raise SistemaNoDisponible(
            f"{MARCA_CAIDO}: el ERP no respondió después de {INTENTOS} intentos ({ultimo_error})."
        )

    # --- Las mismas operaciones que src/erp/sistema.py, con modelos limpios ---

    def buscar_comprobantes(self, cuit: str | None = None, estado: Estado | str | None = None, limite: int = 10) -> list[ComprobanteResumen]:
        parametros = {"limite": limite}
        if cuit:
            parametros["cuit"] = re.sub(r"\D", "", cuit)  # el legacy busca por dígitos
        if estado:
            parametros["estado"] = Estado(estado).value
        datos = self.pedir("GET", "/api/comprobantes", "lectura", params=parametros)
        return [ComprobanteResumen.model_validate(d) for d in datos]

    def consultar_comprobante(self, comprobante_id: int) -> ComprobanteDetalle:
        return ComprobanteDetalle.model_validate(self.pedir("GET", f"/api/comprobantes/{comprobante_id}", "lectura"))

    def consultar_auditoria(self, comprobante_id: int) -> Auditoria:
        return Auditoria.model_validate(self.pedir("GET", f"/api/comprobantes/{comprobante_id}/auditoria", "lectura"))

    def confirmar_carga(self, comprobante_id: int, articulo_erp: str, usuario: str) -> Comprobante:
        datos = self.pedir("POST", f"/api/comprobantes/{comprobante_id}/confirmar", "escritura",
                           json={"COD_ARTICULO": articulo_erp, "OPERADOR": usuario})
        return Comprobante.model_validate(datos)

    def anular_comprobante(self, comprobante_id: int, motivo: str, usuario: str) -> Comprobante:
        datos = self.pedir("POST", f"/api/comprobantes/{comprobante_id}/anular", "escritura",
                           json={"MOTIVO": motivo, "OPERADOR": usuario})
        return Comprobante.model_validate(datos)


# --- Funciones con la firma de src/erp/sistema.py: las que usa el servidor MCP ---

_cliente: ClienteLegacy | None = None


def cliente() -> ClienteLegacy:
    global _cliente
    if _cliente is None:
        _cliente = ClienteLegacy()
    return _cliente


def _json(modelo) -> Any:
    if isinstance(modelo, list):
        return [m.model_dump(mode="json") for m in modelo]
    return modelo.model_dump(mode="json")


def buscar_comprobantes(cuit: str | None = None, estado: Estado | None = None, limite: int = 10) -> list[dict]:
    return _json(cliente().buscar_comprobantes(cuit, estado, limite))


def consultar_comprobante(comprobante_id: int) -> dict:
    return _json(cliente().consultar_comprobante(comprobante_id))


def consultar_auditoria(comprobante_id: int) -> dict:
    return _json(cliente().consultar_auditoria(comprobante_id))


def confirmar_carga(comprobante_id: int, articulo_erp: str, usuario: str) -> dict:
    return _json(cliente().confirmar_carga(comprobante_id, articulo_erp, usuario))


def anular_comprobante(comprobante_id: int, motivo: str, usuario: str) -> dict:
    return _json(cliente().anular_comprobante(comprobante_id, motivo, usuario))


def antes_despues(comprobante_id: int, cliente_legacy: ClienteLegacy | None = None) -> str:
    """El registro crudo del legacy y el modelo limpio, para la evidencia."""
    crudo = (cliente_legacy or cliente()).pedir("GET", f"/api/comprobantes/{comprobante_id}", "lectura")
    texto = json.dumps(crudo, ensure_ascii=False, indent=2)
    limpio = json.dumps(ComprobanteDetalle.model_validate(crudo).model_dump(mode="json"), ensure_ascii=False, indent=2)
    return (f"== Antes: GET /api/comprobantes/{comprobante_id} del legacy (DATOS) ==\n{texto}\n\n"
            f"== Después: ComprobanteDetalle del adaptador ==\n{limpio}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Dato crudo del legacy y su versión limpia")
    parser.add_argument("--antes-despues", type=int, metavar="ID", required=True)
    print(antes_despues(parser.parse_args().antes_despues))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
