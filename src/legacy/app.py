"""Sistema legacy simulado: la API de un Tango Gestión viejo de AgroDemo S.A. (datos ficticios).

Se comporta como el sistema de un cliente real, no como uno pensado para el agente:
- Nombres de columna de la base vieja (CUIT_PROV, IMP_TOTAL, FECHA_EMI…) y un sobre propio
  {"RESULTADO": "OK" | "ERROR", ...}. Los errores de negocio vuelven con HTTP 200 y RESULTADO=ERROR.
- Datos sucios: cada registro sale con el formato del módulo que lo grabó (ver _sucio). Fechas en
  dos formatos, montos como texto argentino, nulos como "", "N/A" o "NULL", estados con mayúsculas
  mezcladas, CUIT sin guiones, texto con relleno de CHAR(40) y algún nombre con la codificación rota.
- OAuth2 credenciales de cliente en POST /token, con scopes `lectura`, `escritura` y
  `aprobar_gerencia`. El cliente del agente no puede pedir `aprobar_gerencia`.
- Límite de 60 pedidos por minuto por cliente (429 con Retry-After) e Idempotency-Key en las
  escrituras, para que un reintento después de un timeout no cargue dos veces.

Guarda los datos en el SQLite de src/erp/sistema.py (ERP_DB).

Configuración (variables de entorno, nunca en el código):
  LEGACY_JWT_SECRET         firma de los tokens que emite /token
  LEGACY_CLIENT_SECRET      secreto del cliente `agente-facturas` (scopes lectura, escritura)
  LEGACY_GERENCIA_SECRET    opcional: cliente `portal-gerencia` (lectura, aprobar_gerencia)
  LEGACY_LIMITE_POR_MINUTO  opcional, 60 por defecto

Uso: uvicorn src.legacy.app:app --port 8701
"""

from __future__ import annotations

import hmac
import os
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

import jwt
from fastapi import Depends, FastAPI, Form, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from src.erp import sistema
from src.erp.sistema import ErrorERP

DURACION_TOKEN = 300  # segundos
ALGORITMO = "HS256"
SCOPES = {"lectura", "escritura", "aprobar_gerencia"}

# client_id → (variable de entorno con su secreto, scopes que puede pedir)
CLIENTES = {
    "agente-facturas": ("LEGACY_CLIENT_SECRET", {"lectura", "escritura"}),
    "portal-gerencia": ("LEGACY_GERENCIA_SECRET", {"lectura", "aprobar_gerencia"}),
}

app = FastAPI(title="Tango Gestión (simulado) — AgroDemo S.A.", version="7.2-legacy")


def _secreto_jwt() -> str:
    secreto = os.environ.get("LEGACY_JWT_SECRET")
    if not secreto:
        raise RuntimeError("Falta LEGACY_JWT_SECRET: el legacy no puede firmar ni validar tokens.")
    return secreto


# --- OAuth2: credenciales de cliente ---

def _error_oauth(status: int, error: str, descripcion: str) -> JSONResponse:
    # Formato de RFC 6749 §5.2
    return JSONResponse({"error": error, "error_description": descripcion}, status_code=status)


@app.post("/token")
def token(
    grant_type: str = Form(...),
    client_id: str = Form(...),
    client_secret: str = Form(...),
    scope: str = Form(""),
):
    if grant_type != "client_credentials":
        return _error_oauth(400, "unsupported_grant_type", "Solo client_credentials.")
    variable, permitidos = CLIENTES.get(client_id, (None, set()))
    esperado = os.environ.get(variable) if variable else None
    if not esperado or not hmac.compare_digest(client_secret.encode(), esperado.encode()):
        return _error_oauth(401, "invalid_client", "Cliente o secreto incorrectos.")
    pedidos = set(scope.split()) or {"lectura"}
    if not pedidos <= permitidos:
        return _error_oauth(400, "invalid_scope", f"El cliente {client_id} no puede pedir: {', '.join(sorted(pedidos - permitidos))}.")
    ahora = int(time.time())
    claims = {"sub": client_id, "scope": " ".join(sorted(pedidos)), "iat": ahora, "exp": ahora + DURACION_TOKEN}
    return {
        "access_token": jwt.encode(claims, _secreto_jwt(), algorithm=ALGORITMO),
        "token_type": "Bearer",
        "expires_in": DURACION_TOKEN,
        "scope": claims["scope"],
    }


def _sin_autorizacion(descripcion: str) -> HTTPException:
    return HTTPException(401, descripcion, headers={"WWW-Authenticate": 'Bearer error="invalid_token"'})


def _claims(authorization: str | None = Header(default=None)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise _sin_autorizacion("Falta el token Bearer.")
    try:
        return jwt.decode(authorization.removeprefix("Bearer "), _secreto_jwt(), algorithms=[ALGORITMO])
    except jwt.ExpiredSignatureError:
        raise _sin_autorizacion("Token vencido.") from None
    except jwt.InvalidTokenError:
        raise _sin_autorizacion("Token inválido.") from None


# --- Límite de pedidos por cliente (en memoria: alcanza para un proceso simulado) ---

_ventanas: dict[str, deque] = defaultdict(deque)
_candado = threading.Lock()


def _limitar(cliente: str) -> None:
    limite = int(os.environ.get("LEGACY_LIMITE_POR_MINUTO", 60))
    ahora = time.monotonic()
    with _candado:
        ventana = _ventanas[cliente]
        while ventana and ahora - ventana[0] > 60:
            ventana.popleft()
        if len(ventana) >= limite:
            espera = int(60 - (ahora - ventana[0])) + 1
            raise HTTPException(429, "Demasiados pedidos.", headers={"Retry-After": str(espera)})
        ventana.append(ahora)


def requiere(scope: str):
    def dependencia(claims: dict = Depends(_claims)) -> dict:
        if scope not in claims.get("scope", "").split():
            raise HTTPException(
                403, f"El token no tiene el scope '{scope}'.",
                headers={"WWW-Authenticate": f'Bearer error="insufficient_scope", scope="{scope}"'},
            )
        _limitar(claims["sub"])
        return claims
    return dependencia


# --- Datos sucios ---

NULOS = ["", "N/A", None, "NULL", "   "]
VARIANTES_ESTADO = [
    lambda e: e.upper().replace("_", " "),  # PENDIENTE CARGA
    lambda e: e.title(),                     # Pendiente_Carga
    lambda e: f"{e} ",                       # cargada␠
]


def _fecha(iso: str, formato_viejo: bool) -> str:
    return datetime.fromisoformat(iso).strftime("%d/%m/%Y") if formato_viejo else iso


def _monto(total: float, variante: int) -> str | float:
    argentino = f"{total:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return [argentino, f"$ {argentino.removesuffix(',00')}", f"{total:.2f}", total][variante % 4]


def _cuit(cuit: str) -> str:
    return cuit.replace("-", "")


def _mojibake(texto: str) -> str:
    """Lo que pasa cuando un módulo grabó UTF-8 y otro lo leyó como Windows-1252 (la página de códigos
    de un Tango sobre SQL Server en español): "METALÚRGICA" → "METALÃšRGICA". Los cinco bytes que
    Windows-1252 no define pasan tal cual, como hace Windows."""
    return "".join(_byte_cp1252(b) for b in texto.encode("utf-8"))


def _byte_cp1252(b: int) -> str:
    try:
        return bytes([b]).decode("cp1252")
    except UnicodeDecodeError:
        return chr(b)


def _sucio(c: dict) -> dict:
    """Un comprobante limpio del ERP con el formato desprolijo de la base vieja.

    La suciedad depende del id para que sea reproducible: cada registro "lo grabó" otra versión
    del sistema. Los tests del adaptador cubren cada tipo.
    """
    i = c["id"]
    razon = c["razon_social"]
    if "Ú" in razon or "Í" in razon:
        razon = _mojibake(razon)
    return {
        "NRO_INTERNO": i,
        "CUIT_PROV": _cuit(c["cuit"]) if i % 2 else f" {_cuit(c['cuit'])}",
        "RAZON_SOC": razon.ljust(40),  # CHAR(40)
        "T_COMP": str(int(c["tipo_comprobante"])),  # "01" → "1"
        "PTO_VTA": f"{c['punto_venta']:04d}",
        "NRO_COMP": f"{c['numero']:08d}",
        "FECHA_EMI": _fecha(c["fecha_emision"], formato_viejo=bool(i % 2)) if "fecha_emision" in c else None,
        "FECHA_VTO": _fecha(c["vencimiento"], formato_viejo=not i % 2) if "vencimiento" in c else None,
        "DESCRIPCION": c.get("producto_servicio"),
        "IMP_TOTAL": _monto(c["total"], i),
        "COD_ARTICULO": c.get("articulo_erp") or NULOS[i % len(NULOS)],
        "ESTADO": VARIANTES_ESTADO[i % 3](c["estado"]),
    }


def _auditoria_sucia(eventos: list[dict]) -> list[dict]:
    sucios = []
    for n, e in enumerate(eventos):
        fecha = datetime.fromisoformat(e["fecha_hora"])
        sucios.append({
            "FECHA_HORA": fecha.strftime("%d/%m/%Y %H:%M:%S") if n % 2 else e["fecha_hora"],
            "OPERADOR": e["usuario"].upper(),
            "OPERACION": e["accion"].upper(),
            "OBS": e["detalle"] or "N/A",
        })
    return sucios


def _ok(datos) -> dict:
    respuesta = {"RESULTADO": "OK", "DATOS": datos}
    if isinstance(datos, list):
        respuesta["REGISTROS"] = len(datos)
    return respuesta


def _error_negocio(exc: ErrorERP) -> dict:
    # Así responde el sistema viejo: HTTP 200 con el error adentro. El adaptador lo detecta.
    return {"RESULTADO": "ERROR", "MENSAJE": str(exc)}


# --- Lectura (scope lectura) ---

@app.get("/api/comprobantes")
def listar(cuit: str | None = None, estado: str | None = None, limite: int = 10, _=Depends(requiere("lectura"))):
    try:
        filas = sistema.buscar_comprobantes(None, estado.strip().lower() if estado else None, 100)
    except ValueError:
        return _error_negocio(ErrorERP(f"Estado desconocido: {estado}"))
    if cuit:  # el legacy guarda el CUIT sin guiones: compara solo dígitos
        digitos = "".join(ch for ch in cuit if ch.isdigit())
        filas = [f for f in filas if _cuit(f["cuit"]) == digitos]
    return _ok([_sucio(f) for f in filas[:limite]])


@app.get("/api/comprobantes/{comprobante_id}")
def detalle(comprobante_id: int, _=Depends(requiere("lectura"))):
    try:
        c = sistema.consultar_comprobante(comprobante_id)
    except ErrorERP as exc:
        return _error_negocio(exc)
    return _ok({**_sucio(c), "AUDITORIA": _auditoria_sucia(c["auditoria"])})


@app.get("/api/comprobantes/{comprobante_id}/auditoria")
def auditoria(comprobante_id: int, _=Depends(requiere("lectura"))):
    try:
        a = sistema.consultar_auditoria(comprobante_id)
    except ErrorERP as exc:
        return _error_negocio(exc)
    return _ok({
        "NRO_INTERNO": comprobante_id,
        "RAZON_SOC": a["razon_social"].ljust(40),
        "ESTADO": VARIANTES_ESTADO[comprobante_id % 3](a["estado"]),
        "MOVIMIENTOS": _auditoria_sucia(a["eventos"]),
    })


# --- Escritura (scope escritura / aprobar_gerencia) ---

class Confirmacion(BaseModel):
    COD_ARTICULO: str
    OPERADOR: str


class Anulacion(BaseModel):
    MOTIVO: str
    OPERADOR: str


class Aprobacion(BaseModel):
    OPERADOR: str


# Idempotency-Key → respuesta ya dada. En memoria: el legacy simulado es un solo proceso.
_idempotencia: dict[str, dict] = {}


def _escribir(clave: str | None, operacion, *args) -> dict:
    if clave and clave in _idempotencia:
        return _idempotencia[clave]
    try:
        respuesta = _ok(_sucio(operacion(*args)))
    except ErrorERP as exc:
        respuesta = _error_negocio(exc)
    if clave:
        _idempotencia[clave] = respuesta
    return respuesta


@app.post("/api/comprobantes/{comprobante_id}/confirmar")
def confirmar(comprobante_id: int, cuerpo: Confirmacion, idempotency_key: str | None = Header(default=None),
              _=Depends(requiere("escritura"))):
    return _escribir(idempotency_key, sistema.confirmar_carga, comprobante_id, cuerpo.COD_ARTICULO.strip(), cuerpo.OPERADOR.lower())


@app.post("/api/comprobantes/{comprobante_id}/anular")
def anular(comprobante_id: int, cuerpo: Anulacion, idempotency_key: str | None = Header(default=None),
           _=Depends(requiere("escritura"))):
    return _escribir(idempotency_key, sistema.anular_comprobante, comprobante_id, cuerpo.MOTIVO, cuerpo.OPERADOR.lower())


@app.post("/api/comprobantes/{comprobante_id}/aprobar")
def aprobar(comprobante_id: int, cuerpo: Aprobacion, idempotency_key: str | None = Header(default=None),
            _=Depends(requiere("aprobar_gerencia"))):
    return _escribir(idempotency_key, sistema.aprobar_gerencia, comprobante_id, cuerpo.OPERADOR.lower())


@app.get("/salud")
def salud():
    return {"estado": "ok", "hora": datetime.now(timezone.utc).isoformat(timespec="seconds")}
