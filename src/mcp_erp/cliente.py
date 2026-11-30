"""Script cliente: lista las herramientas del servidor MCP y llama a una.

Uso: python -m src.mcp_erp.cliente
     python -m src.mcp_erp.cliente --herramienta consultar_comprobante --argumentos '{"comprobante_id": 4}'
     --sin-listado   (solo la llamada)
"""

from __future__ import annotations

import argparse
import json

from src.mcp_erp.conexion import HerramientaMCP, listar_herramientas, llamar_herramienta


def _tipo(esquema: dict, definiciones: dict) -> str:
    if "$ref" in esquema:
        esquema = definiciones[esquema["$ref"].split("/")[-1]]
    if "anyOf" in esquema:
        return " | ".join(_tipo(e, definiciones) for e in esquema["anyOf"])
    if "enum" in esquema:
        return "enum[" + ", ".join(esquema["enum"]) + "]"
    tipo = esquema.get("type", "?")
    for regla in ("pattern", "minimum", "maximum", "minLength", "maxLength"):
        if regla in esquema:
            tipo += f" {regla}={esquema[regla]}"
    return tipo


def firma(h: HerramientaMCP) -> str:
    requeridos = h.parametros.get("required", [])
    definiciones = h.parametros.get("$defs", {})
    partes = []
    for nombre, esquema in h.parametros.get("properties", {}).items():
        parte = f"{nombre}: {_tipo(esquema, definiciones)}"
        if nombre not in requeridos:
            parte += f" = {esquema.get('default')}"
        partes.append(parte)
    return f"{h.nombre}(" + ", ".join(partes) + ")"


def main() -> int:
    parser = argparse.ArgumentParser(description="Prueba el servidor MCP del ERP")
    parser.add_argument("--herramienta", default="buscar_comprobantes")
    parser.add_argument("--argumentos", default='{"estado": "pendiente_carga"}')
    parser.add_argument("--sin-listado", action="store_true", help="solo llama, sin listar las herramientas")
    args = parser.parse_args()

    herramientas = [] if args.sin_listado else listar_herramientas()
    if herramientas:
        print(f"== {len(herramientas)} herramientas en el servidor erp-agrodemo ==\n")
    for h in herramientas:
        # Sale de readOnlyHint: es lo que el agente usa para decidir si pide aprobación.
        clase = "solo lectura" if h.solo_lectura else "ESCRITURA: el agente pide aprobación"
        print(f"- {firma(h)}  [{clase}]")
        for linea in h.descripcion.splitlines():
            print(f"    {linea.strip()}" if linea.strip() else "")
    print(f"\n== Llamada: {args.herramienta}({args.argumentos}) ==")
    resultado = llamar_herramienta(args.herramienta, json.loads(args.argumentos))
    print(f"ok={resultado.ok}")
    print(json.dumps(resultado.contenido, ensure_ascii=False, indent=2))
    return 0 if resultado.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
