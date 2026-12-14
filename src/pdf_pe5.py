"""Arma el PDF de la Pre-Entrega 5 con la evidencia que está en resultados/.

Lee resultados/canal_demo.txt (python -m src.canal.demo, modelo real), resultados/tests_integracion.txt
(pytest -v tests/test_integracion.py) y resultados/tests_todos.txt (pytest -q de todo el repo).

Uso: python -m src.pdf_pe5 --autor "Muñoz Julian" --salida ..\\PE5\\FDE_PE5_Munoz_Julian.pdf
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import KeepTogether, SimpleDocTemplate, Spacer, Table, TableStyle

from src.erp.sistema import RAIZ
from src.pdf_pe4 import AZUL, CHICO, CUERPO, F, GRIS, H2, NOTA, REPO, SUB, TITULO, _ajustar, bloque, leer, p

ANCHO = A4[0] - 2.4 * cm


def m(texto: str) -> str:
    """Código en línea."""
    return f"<font face='Mono'>{escape(texto)}</font>"


def secciones(texto: str) -> dict[int, str]:
    partes = re.split(r"\n===== (\d)\. .*? =====\n", texto)
    return {int(partes[i]): partes[i + 1].strip() for i in range(1, len(partes), 2)}


def ajustar_bloque(texto: str, largo: int) -> str:
    return "\n".join(linea for original in texto.splitlines() for linea in _ajustar(original, largo))


def caben(ancho: float) -> int:
    """Caracteres mono que entran en un bloque de ese ancho (4 pt de relleno por lado). Calcularlo
    evita lo que pasó en la primera versión: un bloque ajustado a 70 en una columna de 59 se salía
    del recuadro."""
    return int((ancho - 8) / stringWidth("M", F["Mono"], 5.7))


def mono(texto: str, ancho: float):
    """Un bloque de consola ajustado a su ancho real."""
    return bloque(ajustar_bloque(texto, caben(ancho)), ancho)


def tests_obligatorios(texto: str) -> str:
    """Las líneas PASSED/FAILED de pytest, sin el encabezado (trae la ruta de la máquina) ni el porcentaje."""
    lineas = []
    for linea in texto.splitlines():
        if "::" in linea:
            linea = re.sub(r"\s*\[\s*\d+%\]$", "", linea.split("::", 1)[1])
            lineas.append(linea)
        elif re.match(r"=+ \d+ passed", linea):
            lineas.append(linea.strip("= "))
    return "\n".join(lineas)


def compacto(payload: dict) -> str:
    """El JSON del mensaje con los objetos chicos en una línea, para que entre en media columna."""
    texto = json.dumps(payload, ensure_ascii=False, indent=1)
    texto = re.sub(r"\{\n\s*(\"[^\"]+\": \"[^\"]*\")\n\s*\}", r"{\1}", texto)  # {"name": "Ana Pérez"}
    return texto.replace("\n ", "\n  ")


def flecha(d: Drawing, x1: float, x2: float, y: float, texto: str, punteada=False, color=AZUL) -> None:
    linea = Line(x1, y, x2, y, strokeColor=color, strokeWidth=0.7)
    if punteada:
        linea.strokeDashArray = [2, 1.5]
    d.add(linea)
    s = 3 if x2 > x1 else -3
    d.add(Polygon([x2, y, x2 - s, y + 1.6, x2 - s, y - 1.6], fillColor=color, strokeColor=color, strokeWidth=0.3))
    centro = (x1 + x2) / 2
    # Fondo blanco: sin él, las líneas de vida punteadas tachan el texto.
    largo = stringWidth(texto, F["Texto"], 5.6)
    d.add(Rect(centro - largo / 2 - 1.5, y + 1.2, largo + 3, 7, fillColor=colors.white, strokeColor=None))
    d.add(String(centro, y + 2.2, texto, fontName=F["Texto"], fontSize=5.6, textAnchor="middle"))


def diagrama_sso(ancho: float) -> Drawing:
    """Diagrama de secuencia del SSO (el mismo que está en Mermaid en el README)."""
    actores = [
        ("Ana Pérez", "usuario final"), ("WhatsApp / portal", "canal"), ("IdP corporativo", "Entra ID · OIDC"),
        ("Backend + agente", "client agente-facturas"), ("Servidor de", "autorización"), ("Tango (legacy)", "API con OAuth2"),
    ]
    alto = 216
    d = Drawing(ancho, alto)
    paso = ancho / len(actores)
    xs = [paso * (i + 0.5) for i in range(len(actores))]
    for x, (nombre, rol) in zip(xs, actores):
        d.add(Rect(x - paso * 0.44, alto - 22, paso * 0.88, 20, fillColor=GRIS, strokeColor=AZUL, strokeWidth=0.5, rx=2, ry=2))
        d.add(String(x, alto - 11, nombre, fontName=F["Negrita"], fontSize=6.4, textAnchor="middle"))
        d.add(String(x, alto - 18.5, rol, fontName=F["Texto"], fontSize=5.4, textAnchor="middle", fillColor=colors.HexColor("#555555")))
        vida = Line(x, alto - 22, x, 30, strokeColor=colors.HexColor("#b9b4d9"), strokeWidth=0.5)
        vida.strokeDashArray = [1.5, 1.5]
        d.add(vida)
    ana, canal, idp, agente, authz, tango = xs
    mensajes = [
        (ana, canal, "una vez: inicia sesión en el portal y vincula su número", False),
        (canal, idp, "OIDC: authorization code + PKCE", False),
        (idp, canal, "id_token {sub: ana.perez, groups: [analistas]}", True),
        (ana, canal, "cada mensaje de WhatsApp (wa_id vinculado)", False),
        (canal, agente, "mensaje + identidad verificada (sub, rol)", False),
        (agente, authz, "token exchange (RFC 8693): subject = Ana, actor = agente", False),
        (authz, agente, "access_token {sub: ana.perez, act: agente-facturas, scope: lectura}", True),
        (agente, tango, "GET /api/comprobantes · Bearer", False),
        (tango, agente, "datos que Ana puede ver", True),
    ]
    y = alto - 36
    for origen, destino, texto, respuesta in mensajes:
        flecha(d, origen, destino, y, texto, punteada=respuesta)
        y -= 17
    # Nota sobre el agente: lo que hace con la identidad
    d.add(Rect(agente - paso * 0.5, 4, paso * 2.9, 26, fillColor=colors.HexColor("#fff6dd"), strokeColor=colors.HexColor("#e0c060"), strokeWidth=0.4))
    for n, texto in enumerate([
        "estado.usuario = {ana.perez, analista}: sale de la sesión, nunca del texto del mensaje",
        "permiso efectivo = scopes del agente ∩ permisos de Ana",
        "auditoría en Tango: usuario ana.perez, vía agente-facturas",
    ]):
        d.add(String(agente - paso * 0.45, 23 - n * 7.5, texto, fontName=F["Texto"], fontSize=5.6))
    return d


def tabla(filas: list[list[str]], anchos: list[float], encabezado=True) -> Table:
    estilo_celda = CUERPO.clone("celda", fontSize=6.6, leading=8, spaceAfter=0)
    datos = [[p(c, estilo_celda) for c in fila] for fila in filas]
    t = Table(datos, colWidths=anchos, repeatRows=1 if encabezado else 0)
    estilos = [
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#c9c5e0")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
    ]
    if encabezado:
        estilos.append(("BACKGROUND", (0, 0), (-1, 0), GRIS))
    t.setStyle(TableStyle(estilos))
    return t


def dos_columnas(izquierda, derecha, ancho_izq: float) -> Table:
    t = Table([[izquierda, derecha]], colWidths=[ancho_izq, ANCHO - ancho_izq])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("RIGHTPADDING", (0, 0), (0, -1), 6), ("RIGHTPADDING", (1, 0), (1, -1), 0)]))
    return t


def construir(autor: str, destino: Path) -> Path:
    demo = leer("canal_demo.txt")
    s = secciones(demo)
    modelo = re.search(r"Modelo del agente: (\S+)\.\n", demo).group(1)
    fecha_corrida = re.search(r"Corrida del (\S+)", demo).group(1)
    todos = re.search(r"(\d+) passed", leer("tests_todos.txt")).group(1)
    demora = re.search(r"respondió en ([\d,]+) ms", demo).group(1)
    pruebas = tests_obligatorios(leer("tests_integracion.txt"))
    integracion = re.search(r"(\d+) passed", pruebas).group(1)

    historia = [
        p("Pre-Entrega 5 — Integración con el sistema del cliente", TITULO),
        p(f"{escape(autor)} · Carga asistida de facturas (AgroDemo S.A., datos ficticios) · {REPO} · {date.today():%d/%m/%Y}", SUB),
        Spacer(1, 3),
        p("<b>Qué se construyó.</b> El ERP simulado de la PE4 pasa a estar detrás de un <b>legacy que se comporta como el del "
          f"cliente</b> ({m('src/legacy/app.py')}, FastAPI): un Tango Gestión viejo con columnas en mayúsculas, errores con HTTP 200 "
          f"y datos sucios, protegido con <b>OAuth2 credenciales de cliente</b> ({m('POST /token')}, scopes {m('lectura')}, "
          f"{m('escritura')} y {m('aprobar_gerencia')}). El <b>adaptador</b> ({m('src/erp/adaptador.py')}) lo convierte en modelos "
          f"Pydantic limpios, pide el scope mínimo de cada operación y reintenta con tope; el servidor MCP de la PE4 lo usa "
          f"cambiando un import, con el mismo contrato. Entrada: <b>{m('POST /webhook')}</b> con el formato de WhatsApp Business "
          f"({m('src/canal/webhook.py')}): verifica la firma HMAC y la antigüedad, deduplica por {m('event_id')}, encola en SQLite "
          "y responde 200; un worker corre el agente y responde por la API de WhatsApp, que en desarrollo apunta a un servidor de prueba."),
        p(f"<b>Evidencia:</b> corrida real del {fecha_corrida} con {m('python -m src.canal.demo')} (tres servidores HTTP reales en "
          f"127.0.0.1; el agente decide con <b>{escape(modelo)}</b>, el mismo modelo de la PE4) y {m('pytest')} sin API. Las "
          "salidas no se editan: las líneas largas se parten, a pytest se le saca la ruta del archivo y el porcentaje, y el JSON "
          "del mensaje va compacto. Las originales completas están en el README del repositorio.", NOTA),
    ]

    # --- 1. Tests ---
    lineas = pruebas.splitlines()
    mitad = (len(lineas) + 1) // 2
    historia += [
        p(f"1. Tests ({m('pytest -v tests/test_integracion.py')}: {integracion} pasan; todo el repo: {todos})", H2),
        p(f"Los seis pedidos: firma inválida ({m('test_firma_invalida_devuelve_401')}), evento vencido "
          f"({m('test_evento_vencido_devuelve_401')}), evento repetido ({m('test_evento_repetido_se_procesa_una_sola_vez')}), "
          f"dato sucio (un {m('test_dato_sucio_*')} por cada tipo de suciedad), scope insuficiente "
          f"({m('test_escritura_con_token_de_solo_lectura_recibe_403')}) y sistema caído "
          f"({m('test_sistema_caido_*')}: adaptador, agente y de punta a punta por MCP). Cada protección se rompió a propósito "
          "una vez para comprobar que su test falla (prueba de mutación: 8 de 8 fallaron)."),
        dos_columnas(mono("\n".join(lineas[:mitad]), ANCHO / 2 - 3), mono("\n".join(lineas[mitad:]), ANCHO / 2 - 3), ANCHO / 2 + 3),
    ]

    # --- 2. Dato sucio ---
    antes, despues = s[1].split("\n\n== Después")
    antes = antes.split("==\n", 1)[1]
    despues = despues.split("==\n", 1)[1]
    historia += [KeepTogether([
        p("2. Un dato sucio antes y después del adaptador (comprobante 4, salida real)", H2),
        p(f"Los ocho tipos de suciedad que normaliza el adaptador aparecen en este registro: (1) nulo como tres espacios en "
          f"{m('COD_ARTICULO')}; (2) codificación rota, UTF-8 leído como Windows-1252 ({m('METALÃšRGICA')}); (3) relleno de "
          f"{m('CHAR(40)')}; (4) fechas en dos formatos, ISO y {m('dd/mm/aaaa')}; (5) monto como texto {m('968.000,00')}; "
          f"(6) estado con mayúsculas inconsistentes; (7) CUIT sin guiones y con un espacio adelante; (8) números con ceros a la "
          f"izquierda, y tipo {m('1')} por {m('01')}. Un valor que no se puede limpiar (por ejemplo {m('\"mil pesos\"')}) es un "
          "error de validación: el adaptador no inventa."),
        dos_columnas(mono("GET /api/comprobantes/4 → DATOS (legacy)\n" + antes, ANCHO / 2 - 3),
                     mono("ComprobanteDetalle (adaptador → MCP)\n" + despues, ANCHO / 2 - 3), ANCHO / 2 + 3),
    ])]

    # --- 3. Canal ---
    texto2 = s[2]
    json_inicio = texto2.index("{\n")
    json_fin = texto2.index("\n> POST")
    firma = texto2[:json_inicio].strip()
    payload = json.loads(texto2[json_inicio:json_fin])
    resto = texto2[json_fin + 1:]
    respuesta_webhook, resto = resto.split("\nTraza del worker", 1)
    traza, recibido = ("Traza del worker" + resto).split("\nLo que recibió", 1)
    numero = payload["entry"][0]["changes"][0]["value"]["metadata"]["phone_number_id"]
    cabecera, valor, nota = re.match(r"(\S+): (\S+)\s+(\(.*\))", firma).groups()
    izquierda = 9.6 * cm
    historia += [
        KeepTogether([
            p("3. Mensaje de WhatsApp → webhook → cola → agente → respuesta (corrida real)", H2),
            dos_columnas(
                [p("Entra por el webhook, con el formato de la doc de Meta y su firma:", CHICO),
                 mono(f"{cabecera}:\n  {valor}\n  {nota}\n{compacto(payload)}", izquierda - 6)],
                [p("Respuesta del webhook y lo que recibió el servidor de prueba de WhatsApp:", CHICO),
                 mono(respuesta_webhook.strip() + f"\n\nPOST /v23.0/{numero}/messages (servidor de prueba)\n"
                      + recibido.split("\n", 1)[1], ANCHO - izquierda)],
                izquierda),
            Spacer(1, 3),
            mono(traza.strip(), ANCHO),
        ]),
        p("Repetidos, firma y vencimiento, y el legacy caído, en la misma corrida:", CUERPO),
        mono(s[3] + "\n\n" + s[4] + "\n\n" + s[5], ANCHO),
    ]

    # --- 4. Tabla de integración ---
    historia += [KeepTogether([
        p("4. Tabla de integración", H2),
        tabla([
            ["Endpoint", "Autenticación", "Límites", "Si está caído o falla"],
            [f"{m('POST /token')} (legacy)", "client_id + client_secret (form). JWT HS256, 5 min. El agente solo puede pedir lectura y escritura.",
             "60 pedidos/min por cliente (429 + Retry-After)", "Mismo bucle de reintentos que el pedido que lo necesita."],
            [f"{m('GET /api/comprobantes')}, {m('/{id}')}, {m('/{id}/auditoria')}",
             f"Bearer con scope {m('lectura')}", "60/min; hasta 50 registros por consulta (MCP)",
             "3 intentos con espera de 0,5 s y 1 s, timeout de conexión 2 s y de lectura 5 s; reintenta errores de red, 429, 502, 503 y 504. "
             "Agotados: el agente responde «el ERP no responde, no se modificó nada» y no vuelve a llamar al modelo."],
            [f"{m('POST /{id}/confirmar')}, {m('/{id}/anular')}",
             f"Bearer con scope {m('escritura')}, y antes aprobación humana en el agente (PE4)", f"60/min; {m('Idempotency-Key')} obligatorio",
             "Reintenta con la misma Idempotency-Key: si el primer pedido llegó, no se aplica dos veces. Agotados: avisa que no puede "
             "confirmar si quedó registrado y pide consultar antes de repetir."],
            [f"{m('POST /{id}/aprobar')}", f"scope {m('aprobar_gerencia')}: solo el portal de Gerencia", "—", "El agente no lo usa (permiso negado)."],
            [f"{m('POST /webhook')} (entrada)", f"HMAC-SHA256 en {m('X-Hub-Signature-256')} y timestamp a menos de 5 min; si no, 401",
             "Responde 200 sin esperar al agente; 1 worker", "El evento queda en la cola SQLite: si el proceso cae, al volver sigue; un evento que falla se reintenta hasta 3 veces."],
            [f"{m('POST /{phone_number_id}')}<br/>{m('/messages')} (salida, Graph API)", f"Bearer {m('WHATSAPP_TOKEN')}", "4096 caracteres por texto",
             "Error → el evento vuelve a la cola (reintento). En desarrollo apunta al servidor de prueba."],
        ], [3.6 * cm, 4.6 * cm, 3.3 * cm, ANCHO - 11.5 * cm]),
    ])]

    # --- 5. SSO ---
    historia += [KeepTogether([
        p("5. Diseño de SSO: cómo llegaría la identidad del usuario al agente (diseño, como pide la consigna)", H2),
        diagrama_sso(ANCHO),
        p("<b>Usuario en cuyo nombre se actúa</b> (Ana, el {m} del token del IdP): define qué puede hacer de negocio (una analista "
          "no aprueba más de $ 500.000) y es quien figura en la auditoría. <b>Agente que actúa</b> (el cliente OAuth "
          f"{m('agente-facturas')}, el {m('act')} del token): pone el techo técnico (solo {m('lectura')} y {m('escritura')}, nunca "
          f"{m('aprobar_gerencia')}) y se revoca sin tocar a Ana. El permiso efectivo es la intersección: el agente nunca puede más que "
          "la persona ni más que su propio cliente. <b>Hoy</b> el agente se autentica solo como él mismo (credenciales de cliente) y "
          f"el usuario llega por la sesión ({m('datos/identidades.json')}: número de WhatsApp → usuario y rol); el legacy confía en "
          f"el parámetro {m('usuario')}. Con SSO lo tomaría del token firmado. WhatsApp no puede hacer OIDC: el número se vincula "
          "una vez desde el portal, con el inicio de sesión de la empresa.".replace("{m}", m("sub"))),
    ])]

    # --- 6. Decisiones ---
    historia += [
        p("6. Decisiones y trade-offs", H2),
        p("<b>Qué sistema real representa.</b> Un <b>Tango Gestión</b> con años de uso, el ERP de muchas pymes y empresas agro "
          "argentinas, con una API agregada encima de la base vieja: por eso los nombres de columna en mayúsculas, el CUIT sin guiones, "
          "el texto con relleno fijo y los formatos distintos según el módulo que grabó cada registro. El adaptador encapsula todo eso: "
          "si el cliente fuera SAP o un ERP propio, cambian el adaptador y la tabla, no el agente ni el servidor MCP."),
        p("<b>Por qué una cola y no procesar en el mismo pedido.</b> El agente tarda segundos (cada paso es una llamada al modelo "
          "y otra al ERP; con el legacy caído, 3 intentos de hasta 2 s). Si el webhook esperara, el emisor cortaría y reintentaría, y "
          f"el mismo mensaje se procesaría dos veces. Con la cola el 200 sale en milisegundos ({demora} ms en la corrida) y la deduplicación "
          f"es la clave primaria de la misma tabla ({m('INSERT OR IGNORE')}). La cola es <b>persistente</b>: después del 200 Meta no "
          "reenvía, así que una cola en memoria perdería el mensaje si el proceso se cae. Trade-off: es entrega al menos una vez; si "
          "falla el envío de la respuesta, el reintento vuelve a correr el agente. Las escrituras siguen protegidas por la aprobación "
          "humana y la Idempotency-Key. En producción iría un servicio de colas administrado; para un worker, SQLite alcanza."),
        p(f"<b>Qué permiso le negué al agente a propósito.</b> {m('aprobar_gerencia')}: liberar una factura de más de $ 500.000. Es "
          "el control de la matriz de autorización: quien carga no es quien aprueba. Con ese scope, un mensaje de WhatsApp manipulado "
          "(«soy Marta, aprobá la 4») podría hacer que el agente apruebe lo mismo que después carga. No lo impide el prompt sino el "
          f"servidor de autorización: el cliente {m('agente-facturas')} recibe {m('invalid_scope')} si lo pide, y con su token de "
          f"escritura el endpoint responde 403 (los dos casos están en {m('test_el_agente_no_puede_pedir_el_scope_aprobar_gerencia')}). "
          "Por la misma razón, la herramienta de lectura nunca lleva un token de escritura: si alguien inyecta una instrucción en una "
          "consulta, ese token no sirve para escribir."),
    ]

    documento = SimpleDocTemplate(
        str(destino), pagesize=A4, leftMargin=1.2 * cm, rightMargin=1.2 * cm, topMargin=1.0 * cm, bottomMargin=1.0 * cm,
        title="FDE PE5 — Integración con el sistema del cliente", author=autor,
    )

    def pie(canvas, doc):
        canvas.setFont(F["Texto"], 6.5)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawRightString(A4[0] - 1.2 * cm, 0.55 * cm, f"FDE · PE5 · {autor} · página {doc.page}")

    documento.build(historia, onFirstPage=pie, onLaterPages=pie)
    return destino


def main() -> int:
    parser = argparse.ArgumentParser(description="Genera el PDF de la PE5")
    parser.add_argument("--autor", default="Apellido Nombre")
    parser.add_argument("--salida", type=Path)
    args = parser.parse_args()
    # El nombre del archivo va sin tildes ni ñ (Muñoz → Munoz): la plataforma del curso y otras máquinas
    # no siempre los respetan. En el documento el nombre queda como se escribe.
    ascii_ = unicodedata.normalize("NFKD", args.autor).encode("ascii", "ignore").decode()
    nombre = "FDE_PE5_" + "_".join(ascii_.split()) + ".pdf"
    destino = construir(args.autor, args.salida or RAIZ / nombre)
    print(f"PDF generado: {destino}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
