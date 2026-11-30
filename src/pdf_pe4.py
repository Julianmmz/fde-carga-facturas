"""Arma el PDF de la Pre-Entrega 4 con la evidencia que está en resultados/.

Uso: python -m src.pdf_pe4 --autor "Apellido Nombre"
     (lee resultados/agente_conversaciones.txt si existe —corrida con el modelo real— y si no,
      resultados/agente_conversaciones_sin_api.txt)
"""

from __future__ import annotations

import argparse
import json
import re
import textwrap
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib.fonts import addMapping
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, KeepTogether, Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table, TableStyle

from src.erp.sistema import RAIZ

RESULTADOS = RAIZ / "resultados"
REPO = "github.com/Julianmmz/fde-carga-facturas"

# Fuentes con tildes y flechas: DejaVu en Linux, Arial/Consolas en Windows; si no, las de base.
CANDIDATAS = {
    "Texto": ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf"],
    "Negrita": ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    "Mono": ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "C:/Windows/Fonts/consola.ttf"],
}
BASE = {"Texto": "Helvetica", "Negrita": "Helvetica-Bold", "Mono": "Courier"}


def _fuentes() -> dict[str, str]:
    nombres = {}
    for nombre, rutas in CANDIDATAS.items():
        ruta = next((r for r in rutas if Path(r).exists()), None)
        if ruta:
            pdfmetrics.registerFont(TTFont(nombre, ruta))
            nombres[nombre] = nombre
        else:
            nombres[nombre] = BASE[nombre]
    if nombres["Texto"] == "Texto":  # para que <b> e <i> funcionen con la fuente registrada
        for negrita, italica, fuente in ((0, 0, "Texto"), (1, 0, "Negrita"), (0, 1, "Texto"), (1, 1, "Negrita")):
            addMapping("Texto", negrita, italica, fuente)
        for negrita in (0, 1):
            for italica in (0, 1):
                addMapping("Mono", negrita, italica, nombres["Mono"])
    return nombres


F = _fuentes()
AZUL = colors.HexColor("#3b2f8f")
GRIS = colors.HexColor("#f3f2f8")

TITULO = ParagraphStyle("titulo", fontName=F["Negrita"], fontSize=13, leading=16, textColor=AZUL)
SUB = ParagraphStyle("sub", fontName=F["Texto"], fontSize=8, leading=10, textColor=colors.HexColor("#555555"))
H2 = ParagraphStyle("h2", fontName=F["Negrita"], fontSize=9.5, leading=12, textColor=AZUL, spaceBefore=5, spaceAfter=2)
CUERPO = ParagraphStyle("cuerpo", fontName=F["Texto"], fontSize=7.6, leading=9.4, spaceAfter=2)
NOTA = ParagraphStyle("nota", parent=CUERPO, backColor=colors.HexColor("#fff6dd"), borderPadding=3, spaceBefore=6, spaceAfter=6)
MONO = ParagraphStyle("mono", fontName=F["Mono"], fontSize=5.7, leading=6.8)
MONO_LARGO = ParagraphStyle("mono_largo", parent=MONO, backColor=GRIS, borderPadding=3, spaceBefore=3, spaceAfter=4)
CHICO = ParagraphStyle("chico", parent=CUERPO, fontSize=6.6, leading=8, alignment=TA_CENTER)


def p(texto: str, estilo=CUERPO) -> Paragraph:
    return Paragraph(texto, estilo)


def bloque(texto: str, ancho: float):
    texto = texto.replace("\t", "  ")
    if texto.count("\n") > 40:  # largo: tiene que poder partirse entre páginas
        return Preformatted(texto, MONO_LARGO, maxLineLength=10_000)
    tabla = Table([[Preformatted(texto, MONO, maxLineLength=10_000)]], colWidths=[ancho])
    tabla.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), GRIS),
        ("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#c9c5e0")),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return tabla


ANCHO_LINEA = 150  # caracteres de la fuente mono que entran en el ancho de la página


def _recortar(linea: str, largo: int = ANCHO_LINEA) -> str:
    return linea if len(linea) <= largo else linea[: largo - 1] + "…"


def _ajustar(linea: str, largo: int = ANCHO_LINEA) -> list[str]:
    """Parte una línea larga en varias, con sangría, sin cortar palabras."""
    if len(linea) <= largo:
        return [linea]
    sangria = " " * (len(linea) - len(linea.lstrip()) + 4)
    return textwrap.wrap(linea, largo, subsequent_indent=sangria, break_on_hyphens=False)


def trazas(texto: str) -> str:
    """Las conversaciones completas. Solo se recortan los resultados crudos de las herramientas
    (JSON largo); las decisiones, la pausa, la aprobación y las respuestas se muestran enteras."""
    salida = []
    for linea in texto.splitlines():
        if linea.startswith("(modelo:") or linea.startswith("Guardado en"):
            continue
        if linea.startswith("[ejecutar_herramienta]") or linea.startswith("  [herramienta "):
            salida.append(_recortar(linea))
        else:
            salida += _ajustar(linea)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(salida)).strip()


def cliente_mcp(texto: str) -> str:
    """Firma tipada y primera oración de la descripción de cada herramienta; resultados compactos."""
    salida, en_descripcion, json_pendiente = [], False, []
    for linea in texto.splitlines():
        if json_pendiente or linea in ("[", "{"):
            json_pendiente.append(linea)
            try:
                datos = json.loads("\n".join(json_pendiente))
            except json.JSONDecodeError:
                continue
            filas = datos if isinstance(datos, list) else [datos]
            salida += [_recortar("  " + json.dumps(f, ensure_ascii=False)) for f in filas]
            json_pendiente = []
        elif en_descripcion and linea.startswith("    ") and linea.strip():
            descripcion.append(linea.strip())
        elif linea.startswith("    "):
            continue  # resto de la descripción
        else:
            if en_descripcion:  # fin del primer párrafo: se muestra su primera oración
                oracion = ". ".join(" ".join(descripcion).split(". ")[:2]).rstrip(".") + "."  # etiqueta + 1.ª oración
                salida += _ajustar("    " + oracion)
                en_descripcion = False
            if linea.startswith("- "):
                en_descripcion, descripcion = True, []
            salida += _ajustar(linea)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(salida)).strip()


def leer(nombre: str) -> str:
    return (RESULTADOS / nombre).read_text(encoding="utf-8")


def construir(autor: str, destino: Path) -> Path:
    real = (RESULTADOS / "agente_conversaciones.txt").exists()
    conversaciones = leer("agente_conversaciones.txt" if real else "agente_conversaciones_sin_api.txt")
    modelo = re.search(r"\(modelo: (.*?)\)", conversaciones).group(1)
    ancho = A4[0] - 2.4 * cm
    historia = [
        p("Pre-Entrega 4 — Agente con LangGraph, MCP y aprobación humana", TITULO),
        p(f"{escape(autor)} · Carga asistida de facturas de proveedores (AgroDemo S.A., datos ficticios) · "
          f"{REPO} · {date.today():%d/%m/%Y}", SUB),
        Spacer(1, 4),
        p("<b>Qué hace.</b> Un agente en LangGraph recibe la consulta de un analista y, en un bucle con límite, "
          "<b>decide</b> entre buscar en los documentos (<font face='Mono'>buscar_documentos</font>, el RAG con "
          "permisos por rol de la PE3), consultar el ERP o ejecutar una acción en el ERP a través de un "
          "<b>servidor MCP propio</b> (<font face='Mono'>erp-agrodemo</font>, stdio). Antes de toda escritura el grafo "
          "se pausa con <font face='Mono'>interrupt</font>, muestra la acción y sus parámetros y solo sigue si una "
          "persona aprueba. El estado (<font face='Mono'>mensajes, usuario, pasos, pendiente_aprobacion</font> y "
          "<font face='Mono'>accion</font>) se guarda en un <font face='Mono'>SqliteSaver</font>: cada comando es un "
          "proceso nuevo y la conversación se retoma con el mismo <font face='Mono'>thread_id</font>. El sistema del "
          "cliente es un ERP simulado en SQLite con 6 comprobantes y un registro de auditoría que no se puede modificar."),
    ]
    if real:
        historia.append(p(f"<b>Corrida:</b> todas las trazas son reales, con el modelo <b>{escape(modelo)}</b>.", NOTA))
    else:
        historia.append(p(
            "<b>Cómo se generó esta evidencia.</b> Corrida en <b>modo sin API</b> "
            "(<font face='Mono'>python -m src.agente.demo --sin-api</font>): las decisiones del nodo <i>decidir</i> salen de "
            "un guion (<font face='Mono'>datos/guion_demo.json</font>) y pasan por la misma validación que las del modelo, "
            "y <font face='Mono'>buscar_documentos</font> usa solo la rama BM25 (sin embeddings). Todo lo demás es real: "
            "grafo, <font face='Mono'>interrupt</font>, checkpointer, servidor MCP por stdio, ERP y resultados de las "
            "herramientas. Con <font face='Mono'>GEMINI_API_KEY</font>, <font face='Mono'>python -m src.agente.demo</font> "
            "corre las mismas conversaciones con Gemini y este PDF se regenera con esas trazas.", NOTA))

    # --- Grafo ---
    mermaid = leer("grafo_agente.mmd")
    mermaid = "\n".join(l for l in mermaid.splitlines() if not l.strip().startswith("classDef"))
    imagen = Image(str(RESULTADOS / "grafo_agente.png"), width=7.2 * cm, height=7.2 * cm * 1465 / 1562)
    historia += [
        p("1. Grafo (exportado con <font face='Mono'>get_graph().draw_mermaid()</font> → resultados/grafo_agente.mmd)", H2),
        Table([[
            [imagen, p("Línea punteada: arista condicional. <i>ejecutar_herramienta → decidir</i> es el bucle.", CHICO)],
            [bloque(mermaid.replace("&nbsp;", ""), ancho - 7.9 * cm),
             Spacer(1, 4),
             p("<b>Nodos.</b> <i>decidir</i>: si <font face='Mono'>pasos ≥ max_pasos</font> corta sin llamar al modelo; si no, "
               "pide una <font face='Mono'>Decision</font> validada con Pydantic (herramienta del catálogo + argumentos, o "
               "respuesta) y suma un paso. <i>ejecutar_herramienta</i>: corre la herramienta y vuelve a decidir; para una "
               "escritura verifica que los parámetros sean exactamente los aprobados. <i>pedir_aprobacion</i>: "
               "<font face='Mono'>interrupt(pendiente)</font>. <i>responder</i>: respuesta del modelo, o un mensaje fijo "
               "para rechazo, límite o error. <b>Límite:</b> <font face='Mono'>--max-pasos</font> / "
               "<font face='Mono'>AGENTE_MAX_PASOS</font>, 6 por defecto."),
             ],
        ]], colWidths=[7.6 * cm, ancho - 7.6 * cm], style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]),
    ]

    # --- Conversaciones ---
    historia += [
        p("2. Las 5 conversaciones con su traza de pasos (usuario ana.perez, rol analista; aprobadora marta.gomez)", H2),
        p("La 3 es también la <b>conversación retomada</b>: el primer proceso termina en la pausa; <font face='Mono'>--estado</font> "
          "muestra desde otro proceso lo guardado para <font face='Mono'>conv-3</font>; <font face='Mono'>--aprobar</font> la "
          "retoma en un tercer proceso y una pregunta de seguimiento sigue la misma conversación con el historial. "
          "<font face='Mono'>[decidir n/m]</font> = paso n del máximo m. Resultados de herramientas recortados."),
        bloque(trazas(conversaciones), ancho),
    ]

    # --- MCP ---
    historia += [KeepTogether([
        p("3. Servidor MCP probado: script cliente que lista las herramientas y llama a una", H2),
        p("Firma tipada (tal como la publica el servidor) y primera oración de la descripción; las descripciones completas dicen "
          "cuándo usar cada herramienta, cuándo no y qué devuelve. Segunda llamada: una regla del ERP vuelve como "
          "<font face='Mono'>isError</font>, que el agente le explica al usuario en lugar de fallar."),
        bloque(cliente_mcp(leer("mcp_cliente.txt")), ancho)]),
        p("Tests sin API (<font face='Mono'>pytest tests/test_agente.py</font>, 17 pasan; total del repo: 67): pausa antes de "
          "escribir, aprobada ejecuta, rechazada no ejecuta y lo informa, el usuario lo pone la sesión y no el modelo, "
          "límite de pasos, retomar desde otro proceso con el mismo thread_id, servidor MCP real por stdio.", CUERPO),
    ]

    # --- Bitácora ---
    historia += [
        p("4. Bitácora del asistente de código (Claude Code)", H2),
        p("Una sesión de Claude Code en la nube construyó el servidor, el ERP y el agente a partir de la consigna y los "
          "criterios, que pegué completos. En una sesión local revisamos la entrega y le pedí estos tres cambios al servidor "
          "MCP, en un mismo mensaje y tal como los escribí:"),
        p("<b>Prompt 1.</b> «Agregá al servidor MCP una herramienta de lectura consultar_auditoria(comprobante_id) que devuelva "
          "el historial de auditoría de un comprobante, con parámetros tipados y una descripción que diga cuándo usarla en vez "
          "de consultar_comprobante. Sumá un test.»"),
        p("<b>Prompt 2.</b> «Si mañana alguien agrega una herramienta de escritura al servidor y se olvida de sumarla a "
          "ESCRITURA en el agente, el agente la ejecutaría sin pedir aprobación. Hacé que eso no pueda pasar sin que falle un "
          "test.» → Cada herramienta declara <font face='Mono'>readOnlyHint</font> y el agente pide aprobación para toda la "
          "que no se declare de solo lectura; un test falla si una herramienta no lo declara."),
        p("<b>Prompt 3.</b> «Revisá con el modelo real si las descripciones del servidor alcanzan para que elija bien entre "
          "buscar_comprobantes, consultar_comprobante y consultar_auditoria. Probalo con preguntas que puedan confundirlo y "
          "mejorá la descripción que falle.» → <font face='Mono'>src/mcp_erp/evaluar_descripciones.py</font>: 12 preguntas, "
          "dos veces cada una; primera elección correcta en 24/24."),
        p("<b>Error del asistente detectado y corregido.</b> La descripción que escribió para "
          "<font face='Mono'>consultar_auditoria</font> no decía que trabaja de a un comprobante, y la de "
          "<font face='Mono'>buscar_comprobantes</font> no decía que «cargada» no informa por quién. Con el modelo real, "
          "«¿Qué comprobantes cargó ana.perez?» respondió el 3 y el 6, cuando el 3 lo cargó luis.romero. Lo detectó la prueba "
          "del prompt 3 al correr la conversación completa, no solo el primer paso. Se corrigieron las dos descripciones y dos "
          "corridas después respondieron bien (<font face='Mono'>resultados/descripciones_antes.txt</font> y "
          "<font face='Mono'>_despues.txt</font>). <b>Otro error, de la sesión en la nube:</b> sin clave de API presentó como "
          "evidencia conversaciones guionadas (decisiones y respuestas escritas de antemano) y una bitácora con prompts que yo "
          "nunca había usado; se reemplazaron por la corrida real y por esta bitácora."),
    ]

    # --- Decisiones ---
    historia += [
        p("5. Decisiones y trade-offs", H2),
        p("<b>Por qué un agente y no un flujo fijo.</b> Las consultas del analista no siguen un camino único: algunas son solo de "
          "normas (conv. 1), otras solo del ERP (conv. 2) y otras encadenan las dos y dependen de lo que devuelve cada paso "
          "(conv. 3: buscar el id → verificar el comprobante → buscar el artículo en las equivalencias → confirmar; si el "
          "comprobante está bloqueado, no tiene sentido buscar el artículo). Un flujo fijo correría siempre todos los pasos "
          "(más costo y latencia) o necesitaría una rama por combinación. Lo que no debe variar no lo decide el modelo: la "
          "aprobación, el límite, el usuario de la operación y los mensajes de rechazo y de límite están en código."),
        p("<b>Qué acciones exigen aprobación y por qué.</b> Las dos escrituras: <font face='Mono'>confirmar_carga</font> "
          "(según el procedimiento, finalizar la carga no tiene vuelta atrás y habilita el pago) y "
          "<font face='Mono'>anular_comprobante</font> (frena un pago y queda para siempre en auditoría). Las lecturas no, porque "
          "no cambian nada y los permisos por rol ya están en la búsqueda. La aprobación la pide toda herramienta que el "
          "servidor no declare de solo lectura (<font face='Mono'>readOnlyHint</font>), no lo que diga el modelo: una escritura "
          "nueva sin declarar pide aprobación igual; el <font face='Mono'>usuario</font> lo "
          "completa la sesión aunque el modelo mande otro, y el ERP sigue aplicando sus reglas: aprobar en el agente no "
          "reemplaza la aprobación de Gerencia para más de $ 500.000."),
        p("<b>Cómo elegí el límite de pasos.</b> El camino legítimo más largo, una acción, usa 5 decisiones (conv. 3: buscar, "
          "consultar, buscar artículo, confirmar, responder). Con 6 queda margen para un error recuperable (una herramienta "
          "que falla y se corrige) sin dejar que el agente dé vueltas: cada paso es una llamada al modelo con todo el historial, "
          "así que el costo crece con cada vuelta. Una consulta que necesita más (conv. 5: «cada comprobante pendiente») es "
          "señal de que hay que partirla o derivarla; al llegar al límite el agente no llama al modelo, no ejecuta nada pendiente "
          "y dice qué alcanzó a hacer. Es configurable por proceso (<font face='Mono'>--max-pasos</font>) y por entorno."),
    ]

    documento = SimpleDocTemplate(
        str(destino), pagesize=A4, leftMargin=1.2 * cm, rightMargin=1.2 * cm, topMargin=1.0 * cm, bottomMargin=1.0 * cm,
        title="FDE PE4 — Agente con LangGraph, MCP y aprobación humana", author=autor,
    )

    def pie(canvas, doc):
        canvas.setFont(F["Texto"], 6.5)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawRightString(A4[0] - 1.2 * cm, 0.55 * cm, f"FDE · PE4 · {autor} · página {doc.page}")

    documento.build(historia, onFirstPage=pie, onLaterPages=pie)
    return destino


def main() -> int:
    parser = argparse.ArgumentParser(description="Genera el PDF de la PE4")
    parser.add_argument("--autor", default="Apellido Nombre")
    parser.add_argument("--salida", type=Path)
    args = parser.parse_args()
    nombre = "FDE_PE4_" + "_".join(args.autor.split()) + ".pdf"
    destino = construir(args.autor, args.salida or RAIZ / nombre)
    print(f"PDF generado: {destino}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
