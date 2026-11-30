"""Servidor MCP del ERP simulado: 2 herramientas de lectura y 2 de escritura, con parámetros tipados.

Las descripciones son lo que lee el modelo para elegir: dicen cuándo usar cada herramienta,
cuándo NO, y qué devuelve. El contrato (nombres, parámetros y respuestas) es el que se mantiene
en la PE5, cuando src/erp/sistema.py se reemplace por la integración con el sistema legacy.

Las herramientas de escritura no piden permiso: eso lo hace el agente (interrupt de LangGraph)
antes de llamarlas. El servidor sí aplica las reglas del ERP y deja todo en auditoría.

Uso: python -m src.mcp_erp.servidor   (transporte stdio; lo lanza el cliente o el agente)
"""

from __future__ import annotations

from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field

from src.erp import sistema
from src.erp.sistema import ErrorERP, Estado

mcp = FastMCP(
    "erp-agrodemo",
    log_level="WARNING",
    instructions=(
        "ERP de AgroDemo S.A. (datos ficticios). Comprobantes de proveedores: consultar su estado, "
        "confirmar su carga o anularlos. Las escrituras quedan en el registro de auditoría."
    ),
)

ComprobanteId = Annotated[int, Field(ge=1, description="Id interno del comprobante en el ERP (columna `id`).")]
Usuario = Annotated[str, Field(pattern=r"^[a-z][a-z0-9._]{2,29}$", description="Usuario del ERP que hace la operación.")]


def _ejecutar(funcion, *args):
    try:
        return funcion(*args)
    except ErrorERP as exc:
        # Error de negocio: vuelve al agente como resultado con isError, para que lo explique.
        raise ToolError(str(exc)) from exc


@mcp.tool()
def buscar_comprobantes(
    cuit: Annotated[str | None, Field(pattern=r"^\d{2}-\d{8}-\d$", description="CUIT del proveedor, NN-NNNNNNNN-N. Omitir para todos.")] = None,
    estado: Annotated[Estado | None, Field(description="Filtrar por estado. Omitir para todos.")] = None,
    limite: Annotated[int, Field(ge=1, le=50, description="Máximo de comprobantes a devolver.")] = 10,
) -> list[dict]:
    """LECTURA. Lista comprobantes de proveedores del ERP con su estado actual.

    Usar para preguntas como "¿qué facturas están pendientes de carga?" o "¿qué tiene cargado
    el proveedor con CUIT X?", y para encontrar el `id` de un comprobante antes de consultarlo o
    modificarlo. Estados: pendiente_carga, bloqueada (más de $ 500.000, espera a Gerencia),
    aprobada, cargada, anulada. Devuelve id, CUIT, razón social, tipo, punto de venta, número,
    total y estado. No devuelve el artículo ni la auditoría: para eso, consultar_comprobante.
    """
    return _ejecutar(sistema.buscar_comprobantes, cuit, estado, limite)


@mcp.tool()
def consultar_comprobante(comprobante_id: ComprobanteId) -> dict:
    """LECTURA. Devuelve el detalle completo de UN comprobante por su id: proveedor, producto o
    servicio facturado, total, vencimiento, artículo del ERP, estado, si requiere aprobación de
    Gerencia y su historial de auditoría.

    Usar antes de confirmar o anular un comprobante, para verificar que es el correcto. Si no se
    conoce el id, buscarlo primero con buscar_comprobantes.
    """
    return _ejecutar(sistema.consultar_comprobante, comprobante_id)


@mcp.tool()
def confirmar_carga(
    comprobante_id: ComprobanteId,
    articulo_erp: Annotated[str, Field(pattern=r"^ART-\d{4}$", description="Artículo del ERP, formato ART-NNNN. Sale de la tabla de equivalencias de proveedores.")],
    usuario: Usuario,
) -> dict:
    """ESCRITURA (requiere aprobación humana). Confirma la carga de un comprobante pendiente con
    su artículo del ERP. Pasa a estado `cargada` y queda habilitado para el próximo pago.

    Solo para comprobantes en estado pendiente_carga o aprobada. El ERP rechaza uno bloqueado
    (más de $ 500.000 sin aprobación de Gerencia). El artículo tiene que salir de la tabla de
    equivalencias (buscar_documentos), nunca deducirse. Finalizar la carga no tiene vuelta atrás.
    """
    return _ejecutar(sistema.confirmar_carga, comprobante_id, articulo_erp, usuario)


@mcp.tool()
def anular_comprobante(
    comprobante_id: ComprobanteId,
    motivo: Annotated[str, Field(min_length=10, max_length=300, description="Por qué se anula; queda en auditoría.")],
    usuario: Usuario,
) -> dict:
    """ESCRITURA (requiere aprobación humana). Anula un comprobante ya cargado para que no salga
    el pago (procedimiento ante un error detectado después de finalizar la carga).

    Solo para comprobantes en estado `cargada`. No borra nada: el comprobante queda `anulada` y
    el motivo en auditoría. Para corregir datos, después se vuelve a cargar la factura correcta.
    """
    return _ejecutar(sistema.anular_comprobante, comprobante_id, motivo, usuario)


if __name__ == "__main__":
    mcp.run()  # stdio
