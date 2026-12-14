"""ERP simulado de AgroDemo S.A.: comprobantes de proveedores y registro de auditoría en SQLite.

Fue el "sistema del cliente" de la PE4, llamado en proceso por el servidor MCP. Desde la PE5 es
el almacenamiento interno del legacy simulado (src/legacy/app.py): el servidor MCP ya no lo
importa, habla con el legacy por HTTP a través de src/erp/adaptador.py, con el mismo contrato.

Las reglas de negocio son las de los documentos del cliente (documentos/*.md):
- Una factura de más de $ 500.000 queda bloqueada hasta que Gerencia la aprueba
  (matriz_autorizacion). El ERP rechaza confirmar la carga de una bloqueada.
- Finalizar la carga no tiene vuelta atrás: un error se corrige anulando el comprobante
  (procedimiento_carga). Solo se anula un comprobante cargado.
- Toda escritura deja una fila en auditoría con usuario, fecha y hora; la auditoría no se modifica.

Uso: python -m src.erp.sistema --reiniciar   (vuelve a crear la base con los datos ficticios)
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from enum import Enum
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent.parent
RUTA_POR_DEFECTO = RAIZ / "datos" / "erp.sqlite"
UMBRAL_GERENCIA = 500_000  # matriz_autorizacion: más de este total autoriza Gerencia
ARTICULO = re.compile(r"^ART-\d{4}$")


class Estado(str, Enum):
    PENDIENTE_CARGA = "pendiente_carga"  # recibido, el analista todavía no confirmó la carga
    BLOQUEADA = "bloqueada"  # más de $ 500.000, espera la aprobación de Gerencia
    APROBADA = "aprobada"  # Gerencia aprobó; el analista ya puede confirmar la carga
    CARGADA = "cargada"  # carga confirmada: sale en el próximo pago
    ANULADA = "anulada"  # anulada antes del pago, con motivo en auditoría


class ErrorERP(Exception):
    """Una operación que el ERP rechaza por sus reglas. El mensaje es para el usuario."""


ESQUEMA = """
CREATE TABLE comprobantes (
    id INTEGER PRIMARY KEY,
    cuit TEXT NOT NULL,
    razon_social TEXT NOT NULL,
    tipo_comprobante TEXT NOT NULL,
    punto_venta INTEGER NOT NULL,
    numero INTEGER NOT NULL,
    fecha_emision TEXT NOT NULL,
    vencimiento TEXT NOT NULL,
    producto_servicio TEXT NOT NULL,
    total REAL NOT NULL,
    articulo_erp TEXT,
    estado TEXT NOT NULL,
    UNIQUE (cuit, tipo_comprobante, punto_venta, numero)
);
CREATE TABLE auditoria (
    id INTEGER PRIMARY KEY,
    fecha_hora TEXT NOT NULL,
    usuario TEXT NOT NULL,
    accion TEXT NOT NULL,
    comprobante_id INTEGER NOT NULL REFERENCES comprobantes (id),
    detalle TEXT NOT NULL
);
CREATE TRIGGER auditoria_sin_cambios BEFORE UPDATE ON auditoria
BEGIN SELECT RAISE(ABORT, 'el registro de auditoría no se puede modificar'); END;
"""

# Datos ficticios, coherentes con documentos/ y con datos/casos.json.
COMPROBANTES = [
    # cuit, razón social, tipo, pv, número, emisión, vencimiento, producto, total, artículo, estado
    ("30-88888888-4", "ELECTRO SERVICIOS DEMO S.R.L.", "01", 3, 4521, "2026-09-12", "2026-09-17",
     "Reparación de tablero eléctrico en planta de acopio", 101640.00, None, Estado.PENDIENTE_CARGA),
    ("27-77777777-2", "HONORARIOS DEMO CONSULTORA", "11", 1, 217, "2026-10-03", "2026-10-13",
     "Asesoramiento impositivo septiembre", 45000.00, None, Estado.PENDIENTE_CARGA),
    ("30-66666666-2", "AGROINSUMOS DEMO S.A.", "01", 12, 88310, "2026-10-05", "2026-11-04",
     "Semilla de pastura 500 kg", 276250.00, "ART-2205", Estado.CARGADA),
    ("30-44444444-0", "METALÚRGICA DEMO S.A.", "01", 5, 1290, "2026-11-20", "2026-12-20",
     "Mantenimiento de noria y secadora", 968000.00, None, Estado.BLOQUEADA),
    ("30-55555555-1", "TELCO DEMO S.A.", "01", 2, 77801, "2026-11-01", "2026-12-10",
     "Telefonía móvil corporativa noviembre", 89540.00, None, Estado.PENDIENTE_CARGA),
    ("30-33333333-9", "REDES DEMO S.A.", "01", 1, 3310, "2026-11-02", "2026-12-12",
     "Internet de planta y oficina noviembre", 60500.00, "ART-7150", Estado.CARGADA),
]

# Los comprobantes que arrancan cargados necesitan su fila de auditoría: sin ella, "¿quién cargó
# el 6?" no tenía respuesta, aunque el ERP exige auditar toda escritura.
AUDITORIA_INICIAL = [
    # comprobante_id, fecha y hora, usuario, acción, detalle
    (3, "2026-10-06T10:15:00", "luis.romero", "confirmar_carga", "artículo ART-2205"),
    (6, "2026-11-03T09:40:00", "ana.perez", "confirmar_carga", "artículo ART-7150"),
]


def ruta_base() -> Path:
    return Path(os.environ.get("ERP_DB", RUTA_POR_DEFECTO))


def crear_base(ruta: Path | None = None) -> Path:
    """Crea (o recrea) la base con los comprobantes ficticios."""
    ruta = ruta or ruta_base()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.unlink(missing_ok=True)
    with closing(sqlite3.connect(ruta)) as con, con:
        con.executescript(ESQUEMA)
        con.executemany(
            "INSERT INTO comprobantes (cuit, razon_social, tipo_comprobante, punto_venta, numero,"
            " fecha_emision, vencimiento, producto_servicio, total, articulo_erp, estado)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(*fila[:-1], fila[-1].value) for fila in COMPROBANTES],
        )
        con.executemany(
            "INSERT INTO auditoria (comprobante_id, fecha_hora, usuario, accion, detalle) VALUES (?, ?, ?, ?, ?)",
            AUDITORIA_INICIAL,
        )
    return ruta


def _conectar() -> sqlite3.Connection:
    ruta = ruta_base()
    if not ruta.exists():
        crear_base(ruta)
    con = sqlite3.connect(ruta)
    con.row_factory = sqlite3.Row
    return con


def _comprobante(con: sqlite3.Connection, comprobante_id: int) -> dict:
    fila = con.execute("SELECT * FROM comprobantes WHERE id = ?", (comprobante_id,)).fetchone()
    if fila is None:
        raise ErrorERP(f"No existe el comprobante {comprobante_id}.")
    return dict(fila)


def _auditar(con: sqlite3.Connection, usuario: str, accion: str, comprobante_id: int, detalle: str) -> None:
    con.execute(
        "INSERT INTO auditoria (fecha_hora, usuario, accion, comprobante_id, detalle) VALUES (?, ?, ?, ?, ?)",
        (datetime.now().isoformat(timespec="seconds"), usuario, accion, comprobante_id, detalle),
    )


# --- Lectura ---

def buscar_comprobantes(cuit: str | None = None, estado: Estado | None = None, limite: int = 10) -> list[dict]:
    condiciones, parametros = [], []
    if cuit:
        condiciones.append("cuit = ?")
        parametros.append(cuit)
    if estado:
        condiciones.append("estado = ?")
        parametros.append(Estado(estado).value)
    donde = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""
    with closing(_conectar()) as con:
        filas = con.execute(
            f"SELECT id, cuit, razon_social, tipo_comprobante, punto_venta, numero, total, estado"
            f" FROM comprobantes {donde} ORDER BY id LIMIT ?",
            (*parametros, limite),
        ).fetchall()
    return [dict(f) for f in filas]


def _auditoria(con: sqlite3.Connection, comprobante_id: int) -> list[dict]:
    return [
        dict(f) for f in con.execute(
            "SELECT fecha_hora, usuario, accion, detalle FROM auditoria"
            " WHERE comprobante_id = ? ORDER BY id", (comprobante_id,),
        )
    ]


def consultar_comprobante(comprobante_id: int) -> dict:
    with closing(_conectar()) as con:
        comprobante = _comprobante(con, comprobante_id)
        comprobante["auditoria"] = _auditoria(con, comprobante_id)
    comprobante["requiere_aprobacion_gerencia"] = comprobante["total"] > UMBRAL_GERENCIA
    return comprobante


def consultar_auditoria(comprobante_id: int) -> dict:
    """Quién hizo qué y cuándo sobre un comprobante, en orden. Sin los datos de la factura."""
    with closing(_conectar()) as con:
        comprobante = _comprobante(con, comprobante_id)
        eventos = _auditoria(con, comprobante_id)
    return {
        "comprobante_id": comprobante_id,
        "razon_social": comprobante["razon_social"],
        "estado": comprobante["estado"],
        "eventos": eventos,
    }


# --- Escritura ---

def confirmar_carga(comprobante_id: int, articulo_erp: str, usuario: str) -> dict:
    if not ARTICULO.match(articulo_erp):
        raise ErrorERP(f"'{articulo_erp}' no es un código de artículo del ERP (formato ART-NNNN).")
    with closing(_conectar()) as con, con:
        comprobante = _comprobante(con, comprobante_id)
        estado = Estado(comprobante["estado"])
        if estado is Estado.BLOQUEADA:
            raise ErrorERP(
                f"El comprobante {comprobante_id} está bloqueado: supera $ {UMBRAL_GERENCIA:,.0f}"
                " y Gerencia todavía no lo aprobó.".replace(",", ".")
            )
        if estado not in (Estado.PENDIENTE_CARGA, Estado.APROBADA):
            raise ErrorERP(f"El comprobante {comprobante_id} está {estado.value}: no se puede confirmar la carga.")
        con.execute(
            "UPDATE comprobantes SET estado = ?, articulo_erp = ? WHERE id = ?",
            (Estado.CARGADA.value, articulo_erp, comprobante_id),
        )
        _auditar(con, usuario, "confirmar_carga", comprobante_id, f"artículo {articulo_erp}")
        return _comprobante(con, comprobante_id)


def aprobar_gerencia(comprobante_id: int, usuario: str) -> dict:
    """Gerencia libera una factura bloqueada. En la PE5 el legacy la expone con el scope
    aprobar_gerencia, que el agente no puede pedir: es el permiso que se le niega a propósito."""
    with closing(_conectar()) as con, con:
        comprobante = _comprobante(con, comprobante_id)
        if comprobante["estado"] != Estado.BLOQUEADA.value:
            raise ErrorERP(f"El comprobante {comprobante_id} está {comprobante['estado']}: solo se aprueba uno bloqueado.")
        con.execute("UPDATE comprobantes SET estado = ? WHERE id = ?", (Estado.APROBADA.value, comprobante_id))
        _auditar(con, usuario, "aprobar_gerencia", comprobante_id, "aprobación de Gerencia")
        return _comprobante(con, comprobante_id)


def anular_comprobante(comprobante_id: int, motivo: str, usuario: str) -> dict:
    if len(motivo.strip()) < 10:
        raise ErrorERP("La anulación necesita un motivo de al menos 10 caracteres.")
    with closing(_conectar()) as con, con:
        comprobante = _comprobante(con, comprobante_id)
        if comprobante["estado"] != Estado.CARGADA.value:
            raise ErrorERP(
                f"El comprobante {comprobante_id} está {comprobante['estado']}: solo se anula uno cargado."
            )
        con.execute("UPDATE comprobantes SET estado = ? WHERE id = ?", (Estado.ANULADA.value, comprobante_id))
        _auditar(con, usuario, "anular_comprobante", comprobante_id, motivo.strip())
        return _comprobante(con, comprobante_id)


def main() -> int:
    parser = argparse.ArgumentParser(description="ERP simulado")
    parser.add_argument("--reiniciar", action="store_true", help="recrea la base con los datos ficticios")
    args = parser.parse_args()
    if args.reiniciar:
        print(f"Base creada: {crear_base()}")
    for fila in buscar_comprobantes(limite=100):
        print(fila)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
