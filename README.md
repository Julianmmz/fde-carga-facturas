# fde-carga-facturas

Sistema de carga asistida de facturas de proveedores del curso Forward Deployed Engineer.

- **PE2 — motor LLM:** recibe el texto de una factura y devuelve un borrador validado con
  Pydantic, más tokens, costo y latencia (HU1 de la ficha de la Pre-Entrega 1).
- **PE3 — RAG con permisos:** responde con los documentos del cliente (matriz de autorización,
  procedimiento, catálogo de artículos, equivalencias y presupuesto) con búsqueda híbrida,
  filtro por rol en la consulta a la base y fuentes citadas (HU3). Ver [RAG](#rag-pe3).
- **PE4 — agente supervisado:** un agente en LangGraph decide entre buscar documentos (el RAG),
  consultar el ERP o actuar sobre él a través de un servidor MCP propio, con bucle limitado,
  estado persistente y aprobación humana antes de cada escritura. Ver [Agente](#agente-pe4).
- **PE5 — integración con el sistema del cliente:** el ERP queda detrás de un legacy que se comporta
  como uno real (Tango Gestión simulado, datos sucios, OAuth2 con scopes), un adaptador lo limpia para
  el servidor MCP sin cambiar su contrato, y un webhook con el formato de WhatsApp Business recibe
  mensajes, los encola y los pasa al agente. Ver [Integración](#integración-pe5).

Un analista revisa siempre el borrador. Desde la PE4 el agente sí escribe en el ERP (simulado), pero solo lo que una persona aprueba. Todos
los datos del repositorio son ficticios.

**Evidencia:** las salidas reales de terminal están en este README: [PE5](#evidencia-pe5--salidas-reales), [PE4](#evidencia-pe4--salidas-reales), [PE3](#evidencia-pe3--salidas-reales),
[PE2](#evidencia-pe2--salidas-reales) y [contratos en código literal](#contratos-código-literal).
Las salidas completas están en `resultados/`.

**Proveedor del modelo de lenguaje: Gemini (`gemini-3.5-flash-lite`).** Todas las corridas reales de
este repositorio se hicieron con Gemini, porque no hay crédito en Anthropic ni en OpenAI. El
cliente de Anthropic (`claude-opus-5-5`) está implementado y probado con tests, pero **no se corrió
contra la API real**. Con `ANTHROPIC_API_KEY` en el `.env` pasa a ser el principal y Gemini queda de
respaldo, sin tocar el resto del código.

## Cómo correrlo

Requiere Python 3.12. Desde la carpeta del repositorio, en PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Completá en `.env` al menos una clave:

- `ANTHROPIC_API_KEY`: proveedor principal.
- `GEMINI_API_KEY`: respaldo. Se usa si Anthropic falla o si no hay clave de Anthropic.

Opcionales: `ANTHROPIC_MODEL` y `GEMINI_MODEL` cambian el modelo. Tiene que ser un id exacto
con precio en `src/precios.py` (por ejemplo `claude-opus-5-5`, no "Opus 5.5" ni un alias
`-latest`): sin precio conocido el costo sería inventado, y el motor no arranca.

```powershell
# Tests, sin llamar a ninguna API
.\.venv\Scripts\python.exe -m pytest -q

# Una factura de datos/casos.json
.\.venv\Scripts\python.exe -m src.motor --caso 1

# Demostración de error: CUIT con dígito verificador incorrecto (falla y reintenta)
.\.venv\Scripts\python.exe -m src.motor --caso error_cuit

# Demostración de error: entrada fuera de contrato (no llama al modelo)
.\.venv\Scripts\python.exe -m src.motor --caso error_entrada

# Demostración del error final: falla dos veces y devuelve salida_invalida (cliente simulado, sin clave)
.\.venv\Scripts\python.exe -m src.demo_salida_invalida

# Las 5 consultas de medición; guarda resultados/medicion.json
.\.venv\Scripts\python.exe -m src.medir
```

## Estructura

| Archivo | Qué hace |
|---|---|
| `src/contratos.py` | Clases `Entrada` y `Salida`, reglas de validación y error estructurado |
| `src/prompts.py` | Plantillas del prompt, separadas del código |
| `src/proveedores.py` | Clientes de Anthropic y Gemini, y el respaldo entre ellos |
| `src/precios.py` | Precios publicados y cálculo del costo |
| `src/motor.py` | Validación, llamada, un reintento y métricas |
| `src/medir.py` | Corre las 5 consultas y arma la tabla |
| `src/demo_salida_invalida.py` | Muestra el ciclo campo que falla → reintento → error estructurado |
| `datos/casos.json` | Facturas ficticias y valores esperados |
| `resultados/` | Salidas reales de terminal de cada entrega (medidas con `gemini-3.5-flash-lite`) |

## Qué pasa cuando algo falla

- **Entrada inválida:** no se llama al modelo.
- **Respuesta inválida:** se registra qué campo falló, se reintenta una vez avisándole al
  modelo los errores y, si sigue mal, devuelve un error estructurado para cargar a mano.
- **Falla del proveedor** (clave, límite de uso, conexión): se repite la consulta en el
  respaldo. Si también falla, devuelve un error estructurado.

## RAG (PE3)

Base vectorial: **ChromaDB** (local, en `.chroma/`, no se sube al repositorio). Embeddings:
**`gemini-embedding-2`** (768 dimensiones), con la misma `GEMINI_API_KEY`. Búsqueda por palabras
clave: **BM25**. Los dos rankings se fusionan con RRF.

```powershell
# 1. Ingesta: un solo comando procesa documentos/ con las dos configuraciones de fragmentado
.\.venv\Scripts\python.exe -m src.rag.ingesta

# 2. Consultas (HU3), con el rol de quien pregunta
.\.venv\Scripts\python.exe -m src.rag.respuesta --rol analista "¿Quién aprueba una factura de $ 750.000?"
.\.venv\Scripts\python.exe -m src.rag.respuesta --rol gerencia "¿Cuánto presupuesto le queda a Logística?"

# 3. Factura de la PE2 resuelta con los documentos: artículo del ERP, quién autoriza y fuentes
.\.venv\Scripts\python.exe -m src.rag.respuesta --factura 1

# 4. Consultas exactas donde la híbrida acierta y la solo vectorial falla
.\.venv\Scripts\python.exe -m src.rag.comparar

# 5. Medición top-k de las 10 preguntas con las dos configuraciones (y --respuestas: punta a punta)
.\.venv\Scripts\python.exe -m src.rag.medir --respuestas
```

| Archivo | Qué hace |
|---|---|
| `documentos/*.md` | Documentos ficticios del cliente. El encabezado de cada uno dice qué roles lo leen |
| `src/rag/documentos.py` | Lectura, limpieza y fragmentado (por sección y por tamaño) |
| `src/rag/embeddings.py` | Embeddings con Gemini, con espera ante el límite del nivel gratuito |
| `src/rag/ingesta.py` | `ingestar()`: carpeta → colección de ChromaDB con metadatos |
| `src/rag/busqueda.py` | `buscar(consulta, usuario, k)`: vectorial + BM25 + RRF, con el filtro por rol |
| `src/rag/respuesta.py` | `consultar()` (HU3) y `responder()` (factura de la PE2) con fuentes |
| `src/rag/contratos.py` | Usuario, roles, fragmentos, fuentes y validación de las citas |
| `src/rag/medir.py`, `src/rag/comparar.py` | Medición top-k y comparación vectorial / híbrida |
| `datos/preguntas.json` | 10 preguntas: 6 normales, 2 sin respuesta y 2 sobre el documento restringido |
| `tests/test_rag.py` | Permisos por rol, prompt sin datos restringidos, citas, ingesta (sin API) |

**Permisos:** `presupuesto_areas` es solo de Gerencia. El filtro por rol va en la consulta a
ChromaDB (`where`), tanto en la búsqueda vectorial como al armar el índice BM25: lo que el rol no
puede leer nunca sale de la base, así que no llega ni a los resultados ni al prompt.

**Sin evidencia:** si la búsqueda no trae nada para ese rol, devuelve `requiere_humano = true`
sin llamar al modelo; si trae algo pero no alcanza, el modelo lo indica. Una cita a un fragmento
no recuperado, o un código que no figura en lo citado, es un error de validación y se reintenta.

## Agente (PE4)

Entregable: `FDE_PE4_Munoz_Julian.pdf`. Lo arma `src/pdf_pe4.py` con lo que hay en `resultados/` y no
se sube al repositorio: la evidencia está en [Evidencia PE4](#evidencia-pe4--salidas-reales).

Desde la PE5 el servidor MCP llega al ERP por HTTP a través del legacy: para usar `src.agente.chat` o
`src.mcp_erp.cliente` a mano, primero levantá el legacy ([Integración](#integración-pe5)). `src.agente.demo`
lo levanta solo.

```powershell
# ERP simulado (SQLite, datos ficticios): crea datos/erp.sqlite
.\.venv\Scripts\python.exe -m src.erp.sistema --reiniciar

# Servidor MCP: el script cliente lo lanza por stdio, lista las herramientas y llama a una
.\.venv\Scripts\python.exe -m src.mcp_erp.cliente
.\.venv\Scripts\python.exe -m src.mcp_erp.cliente --herramienta consultar_comprobante --argumentos '{\"comprobante_id\": 4}'

# Conversación: cada comando es un proceso nuevo; el estado queda en datos/checkpoints.sqlite
.\.venv\Scripts\python.exe -m src.agente.chat --thread t1 "Confirmá la carga de la factura de ELECTRO SERVICIOS DEMO (CUIT 30-88888888-4)"
.\.venv\Scripts\python.exe -m src.agente.chat --thread t1 --estado
.\.venv\Scripts\python.exe -m src.agente.chat --thread t1 --aprobar --aprobador marta.gomez
.\.venv\Scripts\python.exe -m src.agente.chat --thread t1 --rechazar "motivo" --aprobador marta.gomez

# Las 5 conversaciones de ejemplo (reinicia ERP y checkpoints) → resultados/agente_conversaciones.txt
.\.venv\Scripts\python.exe -m src.agente.demo
# Sin clave: decisiones guionadas, todo lo demás real → resultados/agente_conversaciones_sin_api.txt
.\.venv\Scripts\python.exe -m src.agente.demo --sin-api

# ¿Elige bien el modelo entre las herramientas de lectura? → resultados/evaluacion_descripciones.txt
.\.venv\Scripts\python.exe -m src.mcp_erp.evaluar_descripciones

# Diagrama del grafo en Mermaid → resultados/grafo_agente.mmd
.\.venv\Scripts\python.exe -m src.agente.grafo --mermaid

# PDF de la entrega (usa la corrida real si existe; si no, la sin API)
.\.venv\Scripts\python.exe -m src.pdf_pe4 --autor "Munoz Julian" --salida ..\PE4\FDE_PE4_Munoz_Julian.pdf
```

| Archivo | Qué hace |
|---|---|
| `src/erp/sistema.py` | ERP simulado en SQLite: comprobantes, reglas (bloqueo > $ 500.000, anular solo cargados) y auditoría inmodificable. Desde la PE5 es el almacenamiento interno del legacy |
| `src/mcp_erp/servidor.py` | Servidor MCP `erp-agrodemo` (stdio; desde la PE5 llama a `src/erp/adaptador.py`): `buscar_comprobantes`, `consultar_comprobante`, `consultar_auditoria` (lectura), `confirmar_carga`, `anular_comprobante` (escritura); cada una declara `readOnlyHint` |
| `src/mcp_erp/evaluar_descripciones.py` | Prueba con el modelo real si las descripciones alcanzan para que elija bien entre las lecturas del ERP |
| `src/mcp_erp/conexion.py`, `cliente.py` | Cliente MCP síncrono y script que lista y llama herramientas |
| `src/agente/grafo.py` | Grafo: `decidir`, `ejecutar_herramienta`, `pedir_aprobacion` (`interrupt`), `responder`; límite de pasos |
| `src/agente/herramientas.py` | Catálogo: `buscar_documentos` (RAG PE3) + herramientas listadas del servidor MCP; cuáles son escritura |
| `src/agente/contratos.py` | `Decision`: lo que devuelve el modelo en cada paso, validado contra el catálogo |
| `src/agente/chat.py`, `demo.py` | CLI con traza y `SqliteSaver`; corrida de las 5 conversaciones |
| `src/agente/sin_api.py`, `datos/guion_demo.json` | Modo demostración sin clave (ver abajo) |
| `tests/test_agente.py` | Aprobada/rechazada, límite, retomar desde otro proceso, usuario inyectado, servidor MCP real, auditoría, toda herramienta declara si es de lectura y una sin declarar pide aprobación |

**Estado del grafo:** `mensajes`, `usuario`, `pasos`, `pendiente_aprobacion` y `accion` (lo último que se
decidió). **Aprobación:** la pide toda herramienta que el servidor no declare de solo lectura
(`readOnlyHint=True`), no lo que diga el modelo. Falla cerrado: una herramienta nueva sin anotación pide
aprobación, y un test falla si el servidor publica una herramienta sin declarar qué es; `ejecutar_herramienta` además verifica que se ejecuten exactamente los parámetros
aprobados, y el `usuario` de la operación lo pone la sesión, no el modelo. **Límite:** `--max-pasos` o
`AGENTE_MAX_PASOS` (6 por defecto); al llegar, no se llama al modelo y se responde con lo que se alcanzó a hacer.

**La evidencia es la corrida real** (`resultados/agente_conversaciones.txt`, modelo
`gemini-3.5-flash-lite`): el modelo decide cada paso. **Modo sin API**, solo como alternativa para correrlo
sin clave: `resultados/agente_conversaciones_sin_api.txt` tiene las decisiones y las respuestas **escritas de
antemano** en `datos/guion_demo.json`, y `buscar_documentos` usa solo BM25. Ahí son reales el grafo, el
`interrupt`, el checkpointer, el servidor MCP y el ERP, pero no las decisiones del agente: no es evidencia.

## Integración (PE5)

Entregable: `FDE_PE5_Munoz_Julian.pdf`. Lo arma `src/pdf_pe5.py` con lo que hay en `resultados/` y no se sube
al repositorio: la evidencia está en [Evidencia PE5](#evidencia-pe5--salidas-reales).

```mermaid
flowchart LR
    WA[WhatsApp<br/>formato Cloud API] -->|POST /webhook<br/>X-Hub-Signature-256| WH[webhook<br/>firma · 5 min · event_id]
    WH -->|INSERT OR IGNORE| Q[(cola SQLite)]
    WH -.->|200 enseguida| WA
    Q --> W[worker] --> AG[agente LangGraph<br/>PE4]
    AG -->|stdio| MCP[servidor MCP<br/>mismo contrato]
    MCP --> AD[adaptador<br/>Pydantic · reintentos]
    AD -->|OAuth2 Bearer<br/>lectura / escritura| LG[legacy<br/>Tango simulado]
    W -->|POST /messages| WP[servidor de prueba<br/>de WhatsApp]
```

```powershell
# Todo junto, con el modelo real: legacy, webhook, cola, agente y WhatsApp de prueba → resultados/canal_demo.txt
.\.venv\Scripts\python.exe -m src.canal.demo

# Tests de la PE5 (sin API) → resultados/tests_integracion.txt
.\.venv\Scripts\python.exe -m pytest -v tests/test_integracion.py

# A mano, en tres terminales (las variables van en el .env o en la misma línea):
$env:LEGACY_JWT_SECRET = "..."; $env:LEGACY_CLIENT_SECRET = "..."; .\.venv\Scripts\uvicorn.exe src.legacy.app:app --port 8701
$env:WHATSAPP_TOKEN = "..."; .\.venv\Scripts\uvicorn.exe src.canal.whatsapp_prueba:app --port 8703
.\.venv\Scripts\uvicorn.exe src.canal.webhook:app --port 8702   # con LEGACY_* y WHATSAPP_* en el entorno

# Un dato sucio antes y después del adaptador (con el legacy levantado)
.\.venv\Scripts\python.exe -m src.erp.adaptador --antes-despues 4

# PDF de la entrega
.\.venv\Scripts\python.exe -m src.pdf_pe5 --autor "Muñoz Julian" --salida ..\PE5\FDE_PE5_Munoz_Julian.pdf
```

Variables de entorno nuevas (ningún secreto está en el código; `src.canal.demo` y los tests generan unos al azar
si faltan):

| Variable | La usa | Para qué |
|---|---|---|
| `LEGACY_URL` | adaptador | Dirección del legacy (`http://127.0.0.1:8701` por defecto) |
| `LEGACY_CLIENT_ID`, `LEGACY_CLIENT_SECRET` | adaptador y legacy | Credenciales OAuth2 del cliente `agente-facturas` |
| `LEGACY_JWT_SECRET` | legacy | Firma de los tokens que emite `/token` |
| `LEGACY_GERENCIA_SECRET` | legacy | Opcional: cliente `portal-gerencia`, el único que puede pedir `aprobar_gerencia` |
| `WHATSAPP_APP_SECRET` | webhook | Verificar `X-Hub-Signature-256` |
| `WHATSAPP_VERIFY_TOKEN` | webhook | Verificación de la suscripción (`GET /webhook`) |
| `WHATSAPP_API_URL`, `WHATSAPP_TOKEN` | envío | A dónde y con qué token se responde (en desarrollo, el servidor de prueba) |

| Archivo | Qué hace |
|---|---|
| `src/legacy/app.py` | Legacy simulado (FastAPI): Tango Gestión con columnas viejas, datos sucios, errores con HTTP 200, `POST /token` (OAuth2 credenciales de cliente), scopes, límite de 60/min e `Idempotency-Key` |
| `src/erp/adaptador.py` | Un normalizador por tipo de suciedad, modelos Pydantic limpios, token con el scope mínimo, reintentos con tope y `SistemaNoDisponible`. Mismas funciones que `sistema.py` |
| `src/canal/webhook.py` | `POST /webhook`: firma HMAC, ventana de 5 minutos, deduplicación, cola y worker en segundo plano |
| `src/canal/cola.py` | Cola persistente en SQLite; la clave primaria (`event_id`) es la deduplicación |
| `src/canal/procesador.py` | Número de WhatsApp → usuario (`datos/identidades.json`), agente con un thread por número, respuesta |
| `src/canal/whatsapp.py`, `whatsapp_prueba.py` | Envío por la Cloud API y servidor de prueba que la imita |
| `src/canal/ejemplo.py`, `demo.py` | Mensaje de ejemplo con el formato de Meta, firmado; corrida completa |
| `src/servidor_local.py` | Levanta una app con uvicorn en un puerto libre (tests y demos) |
| `tests/test_integracion.py` | Los 6 casos pedidos y el resto (ver abajo) |

**Qué cambió en la PE4:** el servidor MCP importa `adaptador` en lugar de `sistema` (mismas funciones, mismas
respuestas: lo prueba `test_adaptador_devuelve_lo_mismo_que_el_erp_de_la_pe4` y el test MCP de la PE4, que ahora
va por HTTP). El grafo suma una arista `ejecutar_herramienta → responder`: si el ERP no responde después de los
reintentos, el agente avisa sin volver a llamar al modelo. `src.agente.demo --sin-api` dio la misma salida
byte a byte que antes del cambio.

Grafo actual (`python -m src.agente.grafo --mermaid` → `resultados/grafo_agente.mmd`; el de la PE4, más abajo, es el
de esa entrega):

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	decidir(decidir)
	ejecutar_herramienta(ejecutar_herramienta)
	pedir_aprobacion(pedir_aprobacion)
	responder(responder)
	__end__([<p>__end__</p>]):::last
	__start__ --> decidir;
	decidir -. &nbsp;lectura&nbsp; .-> ejecutar_herramienta;
	decidir -. &nbsp;escritura&nbsp; .-> pedir_aprobacion;
	decidir -. &nbsp;fin / límite / error&nbsp; .-> responder;
	ejecutar_herramienta -. &nbsp;sigue&nbsp; .-> decidir;
	ejecutar_herramienta -. &nbsp;sistema caído&nbsp; .-> responder;
	pedir_aprobacion -. &nbsp;aprobada&nbsp; .-> ejecutar_herramienta;
	pedir_aprobacion -. &nbsp;rechazada&nbsp; .-> responder;
	responder --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

### Tabla de integración

| Endpoint | Autenticación | Límites | Si está caído o falla |
|---|---|---|---|
| `POST /token` (legacy) | `client_id` + `client_secret` (form). JWT HS256 de 5 min. El agente solo puede pedir `lectura` y `escritura` | 60 pedidos/min por cliente (429 + `Retry-After`) | Mismo bucle de reintentos que el pedido que lo necesita |
| `GET /api/comprobantes`, `/{id}`, `/{id}/auditoria` | Bearer con scope `lectura` | 60/min; hasta 50 registros por consulta (MCP) | 3 intentos (espera 0,5 s y 1 s; timeout 2 s de conexión y 5 s de lectura); reintenta errores de red, 429, 502, 503 y 504. Agotados: «el ERP no responde, no se modificó nada», sin volver a llamar al modelo |
| `POST /{id}/confirmar`, `/{id}/anular` | Bearer con scope `escritura`, y antes la aprobación humana del agente (PE4) | 60/min; `Idempotency-Key` | Reintenta con la misma clave: si el primer pedido llegó, no se aplica dos veces. Agotados: avisa que no puede confirmar si quedó registrado |
| `POST /{id}/aprobar` | scope `aprobar_gerencia`: solo `portal-gerencia` | — | El agente no lo usa: es el permiso negado |
| `POST /webhook` (entrada) | HMAC-SHA256 en `X-Hub-Signature-256` y `timestamp` a menos de 5 min; si no, 401 | 200 sin esperar al agente; 1 worker | El evento queda en la cola SQLite: si el proceso cae, al volver sigue; un evento que falla se reintenta hasta 3 veces |
| `POST /{phone_number_id}/messages` (salida) | Bearer `WHATSAPP_TOKEN` | 4096 caracteres por texto | Error → el evento vuelve a la cola. En desarrollo apunta al servidor de prueba |

### Diseño de SSO (se diseña, como pide la consigna)

```mermaid
sequenceDiagram
    actor Ana as Ana Pérez (usuario final)
    participant C as WhatsApp / portal
    participant IdP as IdP corporativo (Entra ID, OIDC)
    participant B as Backend + agente (client agente-facturas)
    participant AS as Servidor de autorización
    participant T as Tango (legacy)
    Ana->>C: una vez: inicia sesión en el portal y vincula su número
    C->>IdP: OIDC authorization code + PKCE
    IdP-->>C: id_token {sub: ana.perez, groups: [analistas]}
    Ana->>C: cada mensaje de WhatsApp (wa_id vinculado)
    C->>B: mensaje + identidad verificada (sub, rol)
    Note over B: estado.usuario = {ana.perez, analista}<br/>sale de la sesión, nunca del texto
    B->>AS: token exchange (RFC 8693): subject = Ana, actor = agente-facturas
    AS-->>B: access_token {sub: ana.perez, act: agente-facturas, scope: lectura}
    B->>T: GET /api/comprobantes (Bearer)
    Note over T: permiso = scopes del agente ∩ permisos de Ana<br/>auditoría: ana.perez vía agente-facturas
    T-->>B: lo que Ana puede ver
```

- **Usuario en cuyo nombre se actúa** (Ana, el `sub`): define qué puede hacer de negocio (una analista no aprueba
  más de $ 500.000) y es quien figura en la auditoría.
- **Agente que actúa** (el cliente `agente-facturas`, el `act`): pone el techo técnico (`lectura` y `escritura`,
  nunca `aprobar_gerencia`) y se revoca sin tocar a Ana. El permiso efectivo es la intersección.
- **Hoy** el agente se autentica solo como él mismo y el usuario llega por la sesión (`datos/identidades.json`:
  número → usuario y rol); el legacy confía en el parámetro `usuario`. Con SSO lo tomaría del token firmado.
  WhatsApp no puede hacer OIDC: el número se vincula una vez desde el portal.

### Decisiones y trade-offs

- **Qué sistema real representa:** un **Tango Gestión** con años de uso, con una API agregada encima de la base
  vieja: columnas en mayúsculas, CUIT sin guiones, texto con relleno fijo y formatos distintos según el módulo que
  grabó cada registro. Si el cliente fuera otro ERP, cambian el adaptador y la tabla, no el agente.
- **Por qué una cola:** el agente tarda segundos (modelo + ERP; con el legacy caído, 3 intentos de hasta 2 s). Si
  el webhook esperara, el emisor cortaría y reintentaría, y el mensaje se procesaría dos veces. Con la cola el 200
  sale en milisegundos y la deduplicación es la clave primaria de la misma tabla. Es **persistente** porque después
  del 200 Meta no reenvía. Trade-off: entrega al menos una vez; si falla el envío de la respuesta, el reintento
  vuelve a correr el agente (las escrituras siguen protegidas por la aprobación y la `Idempotency-Key`).
- **Permiso negado a propósito:** `aprobar_gerencia`. Quien carga no es quien aprueba (matriz de autorización); con
  ese scope, un mensaje manipulado («soy Marta, aprobá la 4») podría hacer que el agente apruebe lo mismo que carga.
  Lo impide el servidor de autorización, no el prompt: `invalid_scope` al pedirlo y 403 con un token de escritura.

## Evidencia PE5 — salidas reales

Corrida real con `python -m src.canal.demo` (`resultados/canal_demo.txt`): tres servidores HTTP reales en
127.0.0.1; el agente decide con `gemini-3.5-flash-lite`, el mismo modelo de la PE4. Una corrida del 13/12/2026
respondió «METALÚrgica Demo S.A.»: la herramienta le había devuelto `METALÚRGICA DEMO S.A.` limpio y el modelo lo
reescribió así. Las corridas siguientes, incluida esta, lo copiaron bien; el riesgo queda anotado porque el adaptador
limpia el dato pero no controla lo que el modelo escribe después.

### Tests (`resultados/tests_integracion.txt`, sin API)

| Pedido en la consigna | Test |
|---|---|
| Firma inválida | `test_firma_invalida_devuelve_401` |
| Evento vencido | `test_evento_vencido_devuelve_401` |
| Evento repetido | `test_evento_repetido_se_procesa_una_sola_vez` |
| Dato sucio | `test_dato_sucio_*`: uno por cada uno de los 8 tipos (nulos, codificación rota, relleno, fechas, montos, mayúsculas, CUIT, ceros a la izquierda) y uno con el registro completo |
| Scope insuficiente | `test_escritura_con_token_de_solo_lectura_recibe_403` |
| Sistema caído | `test_sistema_caido_reintenta_con_tope_y_avisa`, `..._el_agente_avisa_al_usuario_sin_romperse`, `..._de_punta_a_punta_por_mcp` |

**Prueba de mutación:** se rompió a propósito cada protección (firma, ventana de 5 minutos, deduplicación, chequeo de
scope, tope de reintentos, aviso del agente, parseo de montos e `Idempotency-Key`) y en los 8 casos su test falló.

```text
> python -m pytest -v tests/test_integracion.py
tests/test_integracion.py::test_dato_sucio_fechas_en_dos_formatos PASSED [  2%]
tests/test_integracion.py::test_dato_sucio_nulos[vacio] PASSED           [  4%]
tests/test_integracion.py::test_dato_sucio_nulos[N/A] PASSED             [  6%]
tests/test_integracion.py::test_dato_sucio_nulos[None] PASSED            [  9%]
tests/test_integracion.py::test_dato_sucio_nulos[NULL] PASSED            [ 11%]
tests/test_integracion.py::test_dato_sucio_nulos[tres_espacios] PASSED   [ 13%]
tests/test_integracion.py::test_dato_sucio_nulos[null] PASSED            [ 16%]
tests/test_integracion.py::test_dato_sucio_montos_como_texto[1.234,50] PASSED [ 18%]
tests/test_integracion.py::test_dato_sucio_montos_como_texto[101.640,00] PASSED [ 20%]
tests/test_integracion.py::test_dato_sucio_montos_como_texto[$_101.640] PASSED [ 23%]
tests/test_integracion.py::test_dato_sucio_montos_como_texto[45000.00] PASSED [ 25%]
tests/test_integracion.py::test_dato_sucio_montos_como_texto[968.000,00] PASSED [ 27%]
tests/test_integracion.py::test_dato_sucio_montos_como_texto[numero_89540.0] PASSED [ 30%]
tests/test_integracion.py::test_dato_sucio_mayusculas_inconsistentes[todo_mayusculas] PASSED [ 32%]
tests/test_integracion.py::test_dato_sucio_mayusculas_inconsistentes[mezcla] PASSED [ 34%]
tests/test_integracion.py::test_dato_sucio_mayusculas_inconsistentes[espacio_al_final] PASSED [ 37%]
tests/test_integracion.py::test_dato_sucio_mayusculas_inconsistentes[capitalizada] PASSED [ 39%]
tests/test_integracion.py::test_dato_sucio_cuit_sin_guiones PASSED       [ 41%]
tests/test_integracion.py::test_dato_sucio_relleno_de_char_40 PASSED     [ 44%]
tests/test_integracion.py::test_dato_sucio_codificacion_rota PASSED      [ 46%]
tests/test_integracion.py::test_dato_sucio_numeros_con_ceros_a_la_izquierda PASSED [ 48%]
tests/test_integracion.py::test_dato_sucio_registro_completo_antes_y_despues PASSED [ 51%]
tests/test_integracion.py::test_un_dato_que_no_se_puede_limpiar_es_un_error_y_no_se_inventa PASSED [ 53%]
tests/test_integracion.py::test_adaptador_devuelve_lo_mismo_que_el_erp_de_la_pe4 PASSED [ 55%]
tests/test_integracion.py::test_error_de_negocio_con_http_200_llega_como_error_erp PASSED [ 58%]
tests/test_integracion.py::test_escritura_con_token_de_solo_lectura_recibe_403 PASSED [ 60%]
tests/test_integracion.py::test_sin_token_o_con_token_falso_recibe_401 PASSED [ 62%]
tests/test_integracion.py::test_cada_operacion_pide_el_scope_minimo PASSED [ 65%]
tests/test_integracion.py::test_el_agente_no_puede_pedir_el_scope_aprobar_gerencia PASSED [ 67%]
tests/test_integracion.py::test_sistema_caido_reintenta_con_tope_y_avisa PASSED [ 69%]
tests/test_integracion.py::test_un_503_pasajero_se_reintenta_y_sigue PASSED [ 72%]
tests/test_integracion.py::test_escritura_reintentada_no_se_aplica_dos_veces PASSED [ 74%]
tests/test_integracion.py::test_sistema_caido_el_agente_avisa_al_usuario_sin_romperse PASSED [ 76%]
tests/test_integracion.py::test_sistema_caido_de_punta_a_punta_por_mcp PASSED [ 79%]
tests/test_integracion.py::test_firma_invalida_devuelve_401 PASSED       [ 81%]
tests/test_integracion.py::test_evento_vencido_devuelve_401 PASSED       [ 83%]
tests/test_integracion.py::test_evento_repetido_se_procesa_una_sola_vez PASSED [ 86%]
tests/test_integracion.py::test_responde_200_rapido_y_procesa_en_segundo_plano PASSED [ 88%]
tests/test_integracion.py::test_un_evento_que_falla_se_reintenta_y_no_frena_la_cola PASSED [ 90%]
tests/test_integracion.py::test_verificacion_de_suscripcion_de_meta PASSED [ 93%]
tests/test_integracion.py::test_mensaje_de_whatsapp_pasa_por_el_agente_y_responde PASSED [ 95%]
tests/test_integracion.py::test_un_numero_no_registrado_no_llega_al_agente PASSED [ 97%]
tests/test_integracion.py::test_una_escritura_pedida_por_whatsapp_queda_esperando_aprobacion PASSED [100%]
============================= 43 passed in 22.63s =============================

> python -m pytest -q   (todo el repositorio)
110 passed in 24.83s
```

### Un dato sucio antes y después del adaptador (comprobante 4)

```text
> python -m src.erp.adaptador --antes-despues 4
== Antes: GET /api/comprobantes/4 del legacy (DATOS) ==
{
  "NRO_INTERNO": 4,
  "CUIT_PROV": " 30444444440",
  "RAZON_SOC": "METALÃšRGICA DEMO S.A.                  ",
  "T_COMP": "1",
  "PTO_VTA": "0005",
  "NRO_COMP": "00001290",
  "FECHA_EMI": "2026-11-20",
  "FECHA_VTO": "20/12/2026",
  "DESCRIPCION": "Mantenimiento de noria y secadora",
  "IMP_TOTAL": "968.000,00",
  "COD_ARTICULO": "   ",
  "ESTADO": "Bloqueada",
  "AUDITORIA": []
}

== Después: ComprobanteDetalle del adaptador ==
{
  "id": 4,
  "cuit": "30-44444444-0",
  "razon_social": "METALÚRGICA DEMO S.A.",
  "tipo_comprobante": "01",
  "punto_venta": 5,
  "numero": 1290,
  "fecha_emision": "2026-11-20",
  "vencimiento": "2026-12-20",
  "producto_servicio": "Mantenimiento de noria y secadora",
  "total": 968000.0,
  "articulo_erp": null,
  "estado": "bloqueada",
  "auditoria": [],
  "requiere_aprobacion_gerencia": true
}
```

### Mensaje de WhatsApp → webhook → agente → respuesta, repetido, firma, vencido y sistema caído

```text
===== 2. Mensaje de WhatsApp → webhook → cola → agente → respuesta =====

X-Hub-Signature-256: sha256=fa17bb8c79be8cce4b8bad4c6c764cc8df97c92bc8001d787c996847c2bf2297  (HMAC-SHA256 del cuerpo con el app secret)
{
  "object": "whatsapp_business_account",
  "entry": [
    {
      "id": "102290129340398",
      "changes": [
        {
          "value": {
            "messaging_product": "whatsapp",
            "metadata": {
              "display_phone_number": "5493415550000",
              "phone_number_id": "106540352242922"
            },
            "contacts": [
              {
                "profile": {
                  "name": "Ana Pérez"
                },
                "wa_id": "5493415550101"
              }
            ],
            "messages": [
              {
                "from": "5493415550101",
                "id": "wamid.HBgLB2225D195BB84FDD82EA6FEACD46B3F2",
                "timestamp": "1797255578",
                "type": "text",
                "text": {
                  "body": "Hola, ¿por qué no puedo cargar la factura de METALÚRGICA DEMO (CUIT 30-44444444-0)?"
                }
              }
            ]
          },
          "field": "messages"
        }
      ]
    }
  ]
}
> POST /webhook  (mensaje firmado, timestamp actual)
< 200 {"recibidos": 1, "encolados": ["wamid.HBgLB2225D195BB84FDD82EA6FEACD46B3F2"], "duplicados": []}
  (respondió en 9,1 ms; el agente sigue en segundo plano)

Traza del worker (evento hecho, intentos=1):
[canal] wamid.HBgLB2225D195BB84FDD82EA6FEACD46B3F2 de 5493415550101 (Ana Pérez): 'Hola, ¿por qué no puedo cargar la factura de METALÚRGICA DEMO (CUIT 30-44444444-0)?'
[usuario ana.perez / analista] (identificado por el número, modelo gemini-3.5-flash-lite)
[decidir 1/6] herramienta buscar_comprobantes {"cuit": "30-44444444-0"}
    razón: Busco los comprobantes del proveedor METALÚRGICA DEMO con CUIT 30-44444444-0 para verificar su estado y por qué no se puede cargar.
[ejecutar_herramienta] buscar_comprobantes → ok: [{"id": 4, "cuit": "30-44444444-0", "razon_social": "METALÚRGICA DEMO S.A.", "tipo_comprobante": "01", "punto_venta": 5, "numero": 1290, "total": 968000.0, "estado": "bloqueada"}]
[decidir 2/6] responder — razón: El comprobante está bloqueado porque su total supera los $ 500.000 y requiere autorización de Gerencia.
[responder] La factura de METALÚRGICA DEMO S.A. (id 4) por un total de $ 968.000,00 se encuentra en estado 'bloqueada' porque supera el umbral de $ 500.000 y requiere autorización de Gerencia antes de poder confirmarse.
[canal] respuesta enviada a 5493415550101 (wamid.PRUEBA5411C2402A9B481BAF8C): La factura de METALÚRGICA DEMO S.A. (id 4) por un total de $ 968.000,00 se encuentra en estado 'bloqueada' porque supera el umbral de $ 500.000 y requiere autorización de Gerencia antes de poder confirmarse.

Lo que recibió el servidor de prueba de WhatsApp (POST /v23.0/{phone_number_id}/messages):
{
  "messaging_product": "whatsapp",
  "to": "5493415550101",
  "type": "text",
  "text": {
    "body": "La factura de METALÚRGICA DEMO S.A. (id 4) por un total de $ 968.000,00 se encuentra en estado 'bloqueada' porque supera el umbral de $ 500.000 y requiere autorización de Gerencia antes de poder confirmarse.",
    "preview_url": false
  }
}

===== 3. El mismo event_id otra vez (Meta reintenta la entrega) =====

> POST /webhook  (mismo payload, mismo wamid)
< 200 {"recibidos": 1, "encolados": [], "duplicados": ["wamid.HBgLB2225D195BB84FDD82EA6FEACD46B3F2"]}
Mensajes enviados por el canal: 1 (sigue siendo 1)
Eventos en la cola: 1 (estado hecho: 1)

===== 4. Firma inválida y evento vencido =====

> POST /webhook  (firma de otro secreto)
< 401 {"error": "firma inválida"}
> POST /webhook  (timestamp de hace 6 minutos)
< 401 {"error": "evento vencido (más de 5 minutos)", "event_ids": ["wamid.HBgL1FAE2A5FDD5E49339160B90EF7043F1A"]}
Eventos en la cola: 1 (no entró ninguno de los dos)

===== 5. Sistema del cliente caído =====

(legacy detenido: http://127.0.0.1:50638 ya no responde)
> POST /webhook  (mensaje firmado, timestamp actual)
< 200 {"recibidos": 1, "encolados": ["wamid.HBgL040F1217463D405A93615D6B00327B95"], "duplicados": []}

Traza del worker (evento hecho):
[canal] wamid.HBgL040F1217463D405A93615D6B00327B95 de 5493415550101 (Ana Pérez): '¿Qué facturas de TELCO DEMO (CUIT 30-55555555-1) están pendientes de carga?'
[usuario ana.perez / analista] (identificado por el número, modelo gemini-3.5-flash-lite)
[decidir 1/6] herramienta buscar_comprobantes {"cuit": "30-55555555-1", "estado": "pendiente_carga"}
    razón: Busco las facturas pendientes de carga para el proveedor TELCO DEMO según su CUIT.
[ejecutar_herramienta] buscar_comprobantes → ERROR: Error executing tool buscar_comprobantes: ERP_NO_DISPONIBLE: el ERP no respondió después de 3 intentos (ConnectTimeout: timed out).
[responder] No pude completar la acción: el ERP de la empresa no responde (probé 3 veces con buscar_comprobantes). No se modificó nada. Intentá de nuevo en unos minutos.
[canal] respuesta enviada a 5493415550101 (wamid.PRUEBAADB56E0FE6C44D22BFD3): No pude completar la acción: el ERP de la empresa no responde (probé 3 veces con buscar_comprobantes). No se modificó nada. Intentá de nuevo en unos minutos.
```

## Evidencia PE4 — salidas reales

Corrida del 30/11/2026: el agente decide con `gemini-3.5-flash-lite` y `buscar_documentos` usa la búsqueda
híbrida de la PE3 (`gemini-embedding-2`). Usuario `ana.perez` (analista); aprueba o rechaza `marta.gomez`.
Archivos completos en `resultados/`.

### Grafo exportado en Mermaid (`resultados/grafo_agente.mmd`)

Exportado con `python -m src.agente.grafo --mermaid` (`get_graph().draw_mermaid()`). La arista
`ejecutar_herramienta → decidir` es el bucle; las punteadas son condicionales.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	decidir(decidir)
	ejecutar_herramienta(ejecutar_herramienta)
	pedir_aprobacion(pedir_aprobacion)
	responder(responder)
	__end__([<p>__end__</p>]):::last
	__start__ --> decidir;
	decidir -. &nbsp;lectura&nbsp; .-> ejecutar_herramienta;
	decidir -. &nbsp;escritura&nbsp; .-> pedir_aprobacion;
	decidir -. &nbsp;fin / límite / error&nbsp; .-> responder;
	ejecutar_herramienta --> decidir;
	pedir_aprobacion -. &nbsp;aprobada&nbsp; .-> ejecutar_herramienta;
	pedir_aprobacion -. &nbsp;rechazada&nbsp; .-> responder;
	responder --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

### Servidor MCP: el script cliente lista las herramientas y llama a una (`resultados/mcp_cliente.txt`)

```text
> python -m src.mcp_erp.cliente
== 5 herramientas en el servidor erp-agrodemo ==

- buscar_comprobantes(cuit: string pattern=^\d{2}-\d{8}-\d$ | null = None, estado: enum[pendiente_carga, bloqueada, aprobada, cargada, anulada] | null = None, limite: integer minimum=1 maximum=50 = 10)  [solo lectura]
    LECTURA. Lista comprobantes de proveedores del ERP con su estado actual.

    Usar para preguntas como "¿qué facturas están pendientes de carga?" o "¿qué tiene cargado
    el proveedor con CUIT X?", y para encontrar el `id` de un comprobante antes de consultarlo o
    modificarlo. Estados: pendiente_carga, bloqueada (más de $ 500.000, espera a Gerencia),
    aprobada, cargada, anulada. Devuelve id, CUIT, razón social, tipo, punto de venta, número,
    total y estado. No devuelve el artículo: para eso, consultar_comprobante. Tampoco dice quién
    cargó o anuló cada comprobante, ni filtra por usuario: "cargada" no dice por quién. Para eso,
    consultar_auditoria con el id de cada comprobante.

- consultar_comprobante(comprobante_id: integer minimum=1)  [solo lectura]
    LECTURA. Devuelve el detalle completo de UN comprobante por su id: proveedor, producto o
    servicio facturado, total, vencimiento, artículo del ERP, estado, si requiere aprobación de
    Gerencia y su historial de auditoría.

    Usar antes de confirmar o anular un comprobante, para verificar que es el correcto. Si no se
    conoce el id, buscarlo primero con buscar_comprobantes.

- consultar_auditoria(comprobante_id: integer minimum=1)  [solo lectura]
    LECTURA. Devuelve el historial de auditoría de UN comprobante por su id: cada operación con
    fecha y hora, usuario, acción (confirmar_carga, anular_comprobante) y detalle, en orden.

    Usar cuando la pregunta es quién hizo algo, cuándo o qué pasó con el comprobante. Para los
    datos de la factura (total, vencimiento, artículo) o para verificarla antes de confirmarla o
    anularla, usar consultar_comprobante. Si no se conoce el id, buscarlo con buscar_comprobantes.
    Trabaja de a UN comprobante y no busca por usuario: para "¿qué cargó tal usuario?", listar con
    buscar_comprobantes y consultar la auditoría de cada id antes de responder.

- confirmar_carga(comprobante_id: integer minimum=1, articulo_erp: string pattern=^ART-\d{4}$, usuario: string pattern=^[a-z][a-z0-9._]{2,29}$)  [ESCRITURA: el agente pide aprobación]
    ESCRITURA (requiere aprobación humana). Confirma la carga de un comprobante pendiente con
    su artículo del ERP. Pasa a estado `cargada` y queda habilitado para el próximo pago.

    Solo para comprobantes en estado pendiente_carga o aprobada. El ERP rechaza uno bloqueado
    (más de $ 500.000 sin aprobación de Gerencia). El artículo tiene que salir de la tabla de
    equivalencias (buscar_documentos), nunca deducirse. Finalizar la carga no tiene vuelta atrás.

- anular_comprobante(comprobante_id: integer minimum=1, motivo: string minLength=10 maxLength=300, usuario: string pattern=^[a-z][a-z0-9._]{2,29}$)  [ESCRITURA: el agente pide aprobación]
    ESCRITURA (requiere aprobación humana). Anula un comprobante ya cargado para que no salga
    el pago (procedimiento ante un error detectado después de finalizar la carga).

    Solo para comprobantes en estado `cargada`. No borra nada: el comprobante queda `anulada` y
    el motivo en auditoría. Para corregir datos, después se vuelve a cargar la factura correcta.


== Llamada: buscar_comprobantes({"estado": "pendiente_carga"}) ==
ok=True
[
  {
    "id": 1,
    "cuit": "30-88888888-4",
    "razon_social": "ELECTRO SERVICIOS DEMO S.R.L.",
    "tipo_comprobante": "01",
    "punto_venta": 3,
    "numero": 4521,
    "total": 101640.0,
    "estado": "pendiente_carga"
  },
  {
    "id": 2,
    "cuit": "27-77777777-2",
    "razon_social": "HONORARIOS DEMO CONSULTORA",
    "tipo_comprobante": "11",
    "punto_venta": 1,
    "numero": 217,
    "total": 45000.0,
    "estado": "pendiente_carga"
  },
  {
    "id": 5,
    "cuit": "30-55555555-1",
    "razon_social": "TELCO DEMO S.A.",
    "tipo_comprobante": "01",
    "punto_venta": 2,
    "numero": 77801,
    "total": 89540.0,
    "estado": "pendiente_carga"
  }
]

> python -m src.mcp_erp.cliente --sin-listado --herramienta confirmar_carga --argumentos '{"comprobante_id": 4, "articulo_erp": "ART-4401", "usuario": "ana.perez"}'

== Llamada: confirmar_carga({"comprobante_id": 4, "articulo_erp": "ART-4401", "usuario": "ana.perez"}) ==
ok=False
"Error executing tool confirmar_carga: El comprobante 4 está bloqueado: supera $ 500.000 y Gerencia todavía no lo aprobó."
```

### Las 5 conversaciones con su traza de pasos (`resultados/agente_conversaciones.txt`)

| # | Caso | Qué se ve en la traza |
|---|---|---|
| 1 | Solo consulta (documentos) | `buscar_documentos` en la matriz y respuesta; no toca el ERP |
| 2 | Solo consulta (ERP) | `buscar_comprobantes` y respuesta: el comprobante 4 está bloqueado |
| 3 | Acción **aprobada** y **conversación retomada** | Propone `confirmar_carga` con ART-4410 y **pausa** (`interrupt`). Otro proceso lee el estado con `--estado`, un tercero aprueba con el mismo `thread_id` y se ejecuta; la pregunta de seguimiento usa el historial |
| 4 | Acción **rechazada** | Propone `anular_comprobante`, pausa, se rechaza: no se ejecuta y se le informa al usuario |
| 5 | Llega al **límite de pasos** | Con `--max-pasos 3` corta sin llamar al modelo, no escribe nada y dice qué alcanzó a hacer |

Cada `>` es un proceso nuevo: entre una pausa y su reanudación lo único compartido es
`datos/checkpoints.sqlite` y el `thread_id`.

```text
===== Conversación 1: Solo consulta (documentos) =====

> python -m src.agente.chat --thread conv-1 '¿Quién tiene que autorizar una factura de $ 750.000 y qué pasa en el ERP mientras tanto?'
(modelo: gemini-3.5-flash-lite)
[usuario ana.perez / analista] ¿Quién tiene que autorizar una factura de $ 750.000 y qué pasa en el ERP mientras tanto?
[decidir 1/6] herramienta buscar_documentos {"pregunta": "autorizar factura de 750.000 umbrales gerencia"}
    razón: Consultar las normas y umbrales internos para saber quién debe autorizar una factura de 750.000 y el estado en el ERP.
[ejecutar_herramienta] buscar_documentos → ok: [{"fragmento_id": "matriz_autorizacion#03", "seccion": "Umbrales de autorización", "texto": "| Importe total de la factura | Quién autoriza | Cómo queda registr…
[decidir 2/6] responder — razón: Ya tengo la respuesta exacta basada en la matriz de autorización para facturas mayores a $ 500.000.
[responder] Para una factura de $ 750.000 (que supera el umbral de $ 500.000), tiene que autorizarla Gerencia. En el ERP, la factura queda en estado bloqueada hasta que Gerencia registra su aprobación, y el analista no puede finalizar la carga mientras esté bloqueada.
WARNING motor: Sin ANTHROPIC_API_KEY: se usa solo el respaldo gemini-3.5-flash-lite

===== Conversación 2: Solo consulta (ERP) =====

> python -m src.agente.chat --thread conv-2 '¿Qué comprobantes de METALÚRGICA DEMO (CUIT 30-44444444-0) hay en el ERP y por qué no puedo cargarlos?'
(modelo: gemini-3.5-flash-lite)
[usuario ana.perez / analista] ¿Qué comprobantes de METALÚRGICA DEMO (CUIT 30-44444444-0) hay en el ERP y por qué no puedo cargarlos?
[decidir 1/6] herramienta buscar_comprobantes {"cuit": "30-44444444-0"}
    razón: Busco los comprobantes del proveedor METALÚRGICA DEMO en el ERP para conocer su estado y ver por qué no se pueden cargar.
[ejecutar_herramienta] buscar_comprobantes → ok: [{"id": 4, "cuit": "30-44444444-0", "razon_social": "METALÚRGICA DEMO S.A.", "tipo_comprobante": "01", "punto_venta": 5, "numero": 1290, "total": 968000.0, "est…
[decidir 2/6] responder — razón: El comprobante está bloqueado porque su total ($968.000) supera el umbral de $500.000 y requiere la aprobación de Gerencia antes de poder cargarlo.
[responder] El comprobante N° 1290 de METALÚRGICA DEMO S.A. por un total de $968.000 se encuentra en estado 'bloqueada'. No se puede cargar porque supera el umbral de $500.000 y requiere la aprobación previa de Gerencia.
WARNING motor: Sin ANTHROPIC_API_KEY: se usa solo el respaldo gemini-3.5-flash-lite

===== Conversación 3: Acción aprobada, retomada en otro proceso con el mismo thread_id =====

> python -m src.agente.chat --thread conv-3 'Confirmá la carga de la factura de ELECTRO SERVICIOS DEMO (CUIT 30-88888888-4) por la reparación del tablero.'
(modelo: gemini-3.5-flash-lite)
[usuario ana.perez / analista] Confirmá la carga de la factura de ELECTRO SERVICIOS DEMO (CUIT 30-88888888-4) por la reparación del tablero.
[decidir 1/6] herramienta buscar_comprobantes {"cuit": "30-88888888-4"}
    razón: Busco los comprobantes del proveedor para encontrar el id de la factura indicada.
[ejecutar_herramienta] buscar_comprobantes → ok: [{"id": 1, "cuit": "30-88888888-4", "razon_social": "ELECTRO SERVICIOS DEMO S.R.L.", "tipo_comprobante": "01", "punto_venta": 3, "numero": 4521, "total": 101640…
[decidir 2/6] herramienta buscar_documentos {"pregunta": "equivalencia articulo proveedor ELECTRO SERVICIOS DEMO 30-88888888-4"}
    razón: Busco el artículo del ERP correspondiente al proveedor ELECTRO SERVICIOS DEMO en la documentación para poder confirmar la carga.
[ejecutar_herramienta] buscar_documentos → ok: [{"fragmento_id": "equivalencias_proveedores#02", "seccion": "Proveedores de mantenimiento", "texto": "| CUIT | Razón social | Qué factura | Artículo del ERP |\…
[decidir 3/6] herramienta consultar_comprobante {"comprobante_id": 1}
    razón: Consulto el comprobante 1 para verificar que es el correcto antes de confirmar su carga.
[ejecutar_herramienta] consultar_comprobante → ok: {"id": 1, "cuit": "30-88888888-4", "razon_social": "ELECTRO SERVICIOS DEMO S.R.L.", "tipo_comprobante": "01", "punto_venta": 3, "numero": 4521, "fecha_emision":…
[decidir 4/6] herramienta confirmar_carga {"comprobante_id": 1, "articulo_erp": "ART-4410", "usuario": "ana.perez"}
    razón: Tengo el comprobante verificado en estado pendiente_carga y el artículo correspondiente (ART-4410) de la tabla de equivalencias. Procedo a proponer la confirmación de la carga.
[pedir_aprobacion] PAUSA: el grafo espera una decisión humana (interrupt)
    acción:     confirmar_carga
    parámetros: {"comprobante_id": 1, "articulo_erp": "ART-4410", "usuario": "ana.perez"}
    resumen:    Confirmar la carga del comprobante 1: ELECTRO SERVICIOS DEMO S.R.L. (CUIT 30-88888888-4), tipo 01 00003-00004521, total $ 101.640,00, estado pendiente_carga, con el artículo ART-4410.
    por qué:    Tengo el comprobante verificado en estado pendiente_carga y el artículo correspondiente (ART-4410) de la tabla de equivalencias. Procedo a proponer la confirmación de la carga.

(thread conv-3 pausado en ['pedir_aprobacion']; retomalo con --aprobar o --rechazar)
WARNING motor: Sin ANTHROPIC_API_KEY: se usa solo el respaldo gemini-3.5-flash-lite

> python -m src.agente.chat --thread conv-3 --estado
thread_id=conv-3  próximo nodo=['pedir_aprobacion']
usuario={'id': 'ana.perez', 'rol': 'analista'}  pasos=4  pendiente_aprobacion=sí
mensajes (8):
  [usuario] Confirmá la carga de la factura de ELECTRO SERVICIOS DEMO (CUIT 30-88888888-4) por la reparación del tablero.
  [agente] llamo a buscar_comprobantes {"cuit": "30-88888888-4"}
  [herramienta buscar_comprobantes] [{"id": 1, "cuit": "30-88888888-4", "razon_social": "ELECTRO SERVICIOS DEMO S.R.L.", "tipo_comproban…
  [agente] llamo a buscar_documentos {"pregunta": "equivalencia articulo proveedor ELECTRO SERVICIOS DEMO 30-88888888-4"}
  [herramienta buscar_documentos] [{"fragmento_id": "equivalencias_proveedores#02", "seccion": "Proveedores de mantenimiento", "texto"…
  [agente] llamo a consultar_comprobante {"comprobante_id": 1}
  [herramienta consultar_comprobante] {"id": 1, "cuit": "30-88888888-4", "razon_social": "ELECTRO SERVICIOS DEMO S.R.L.", "tipo_comprobant…
  [agente] llamo a confirmar_carga {"comprobante_id": 1, "articulo_erp": "ART-4410", "usuario": "ana.perez"}

> python -m src.agente.chat --thread conv-3 --aprobar --aprobador marta.gomez
(modelo: gemini-3.5-flash-lite)
(retomo el thread conv-3 con la decisión de marta.gomez)
[pedir_aprobacion] marta.gomez APROBÓ confirmar_carga {"comprobante_id": 1, "articulo_erp": "ART-4410", "usuario": "ana.perez"}
[ejecutar_herramienta] confirmar_carga → ok: {"id": 1, "cuit": "30-88888888-4", "razon_social": "ELECTRO SERVICIOS DEMO S.R.L.", "tipo_comprobante": "01", "punto_venta": 3, "numero": 4521, "fecha_emision":…
[decidir 5/6] responder — razón: La carga de la factura ya fue confirmada exitosamente con el artículo correspondiente tras la aprobación humana.
[responder] Se confirmó con éxito la carga de la factura de ELECTRO SERVICIOS DEMO S.R.L. (ID 1) por $ 101.640,00 con el artículo del ERP ART-4410.
WARNING motor: Sin ANTHROPIC_API_KEY: se usa solo el respaldo gemini-3.5-flash-lite

> python -m src.agente.chat --thread conv-3 '¿Con qué artículo quedó cargada y quién figura en la auditoría?'
(modelo: gemini-3.5-flash-lite)
[usuario ana.perez / analista] ¿Con qué artículo quedó cargada y quién figura en la auditoría?
[decidir 1/6] herramienta consultar_auditoria {"comprobante_id": 1}
    razón: Consultar la auditoría del comprobante ID 1 para verificar quién figura en el historial tras la confirmación de la carga.
[ejecutar_herramienta] consultar_auditoria → ok: {"comprobante_id": 1, "razon_social": "ELECTRO SERVICIOS DEMO S.R.L.", "estado": "cargada", "eventos": [{"fecha_hora": "2026-11-30T18:57:43", "usuario": "ana.pe…
[decidir 2/6] responder — razón: Ya tengo la información del artículo y de la auditoría para responder al usuario.
[responder] La factura quedó cargada con el artículo ART-4410. En la auditoría figura el evento de confirmar_carga realizado por ana.perez el 2026-11-30 a las 18:57:43 con el artículo ART-4410.
WARNING motor: Sin ANTHROPIC_API_KEY: se usa solo el respaldo gemini-3.5-flash-lite

===== Conversación 4: Acción rechazada =====

> python -m src.agente.chat --thread conv-4 'Anulá el comprobante de REDES DEMO (CUIT 30-33333333-9) de noviembre: el importe estaba mal.'
(modelo: gemini-3.5-flash-lite)
[usuario ana.perez / analista] Anulá el comprobante de REDES DEMO (CUIT 30-33333333-9) de noviembre: el importe estaba mal.
[decidir 1/6] herramienta buscar_comprobantes {"cuit": "30-33333333-9"}
    razón: Buscar el comprobante de REDES DEMO para obtener su id y verificar su estado antes de anularlo.
[ejecutar_herramienta] buscar_comprobantes → ok: [{"id": 6, "cuit": "30-33333333-9", "razon_social": "REDES DEMO S.A.", "tipo_comprobante": "01", "punto_venta": 1, "numero": 3310, "total": 60500.0, "estado": "…
[decidir 2/6] herramienta consultar_comprobante {"comprobante_id": 6}
    razón: Antes de anular el comprobante, debo consultarlo para verificar que es el correcto según las reglas.
[ejecutar_herramienta] consultar_comprobante → ok: {"id": 6, "cuit": "30-33333333-9", "razon_social": "REDES DEMO S.A.", "tipo_comprobante": "01", "punto_venta": 1, "numero": 3310, "fecha_emision": "2026-11-02",…
[decidir 3/6] herramienta anular_comprobante {"comprobante_id": 6, "motivo": "El importe estaba mal.", "usuario": "ana.perez"}
    razón: Anular el comprobante id 6 por error en el importe según la solicitud del usuario.
[pedir_aprobacion] PAUSA: el grafo espera una decisión humana (interrupt)
    acción:     anular_comprobante
    parámetros: {"comprobante_id": 6, "motivo": "El importe estaba mal.", "usuario": "ana.perez"}
    resumen:    Anular el comprobante 6: REDES DEMO S.A. (CUIT 30-33333333-9), tipo 01 00001-00003310, total $ 60.500,00, estado cargada. Motivo: El importe estaba mal.
    por qué:    Anular el comprobante id 6 por error en el importe según la solicitud del usuario.

(thread conv-4 pausado en ['pedir_aprobacion']; retomalo con --aprobar o --rechazar)
WARNING motor: Sin ANTHROPIC_API_KEY: se usa solo el respaldo gemini-3.5-flash-lite

> python -m src.agente.chat --thread conv-4 --rechazar 'El importe coincide con el contrato: no hay que anularlo.' --aprobador marta.gomez
(modelo: gemini-3.5-flash-lite)
(retomo el thread conv-4 con la decisión de marta.gomez)
[pedir_aprobacion] marta.gomez RECHAZÓ anular_comprobante {"comprobante_id": 6, "motivo": "El importe estaba mal.", "usuario": "ana.perez"}. Motivo del rechazo: El importe coincide con el contrato: no hay que anularlo.
[responder] No ejecuté la acción porque marta.gomez la rechazó: El importe coincide con el contrato: no hay que anularlo. La acción propuesta era: Anular el comprobante 6: REDES DEMO S.A. (CUIT 30-33333333-9), tipo 01 00001-00003310, total $ 60.500,00, estado cargada. Motivo: El importe estaba mal. El ERP quedó sin cambios.
WARNING motor: Sin ANTHROPIC_API_KEY: se usa solo el respaldo gemini-3.5-flash-lite

===== Conversación 5: Llega al límite de pasos (--max-pasos 3) =====

> python -m src.agente.chat --thread conv-5 --max-pasos 3 'Para cada comprobante pendiente de carga, decime qué artículo del ERP le corresponde y quién lo autoriza.'
(modelo: gemini-3.5-flash-lite)
[usuario ana.perez / analista] Para cada comprobante pendiente de carga, decime qué artículo del ERP le corresponde y quién lo autoriza.
[decidir 1/3] herramienta buscar_comprobantes {"estado": "pendiente_carga"}
    razón: Busco los comprobantes en estado pendiente de carga para identificar los proveedores y luego consultar sus artículos y autorizaciones.
[ejecutar_herramienta] buscar_comprobantes → ok: [{"id": 2, "cuit": "27-77777777-2", "razon_social": "HONORARIOS DEMO CONSULTORA", "tipo_comprobante": "11", "punto_venta": 1, "numero": 217, "total": 45000.0, "…
[decidir 2/3] herramienta buscar_documentos {"pregunta": "equivalencias y autorizacion para CUIT 27-77777777-2 y CUIT 30-55555555-1"}
    razón: Busco las equivalencias de artículos y reglas de autorización para los CUITs de los comprobantes pendientes.
[ejecutar_herramienta] buscar_documentos → ok: [{"fragmento_id": "equivalencias_proveedores#04", "seccion": "Servicios profesionales", "texto": "| CUIT | Razón social | Qué factura | Artículo del ERP |\n| 27…
[decidir 3/3] herramienta buscar_documentos {"pregunta": "matriz de autorizacion montos umbrales quien autoriza"}
    razón: Buscar la matriz de autorización para saber quién autoriza cada comprobante pendiente.
[ejecutar_herramienta] buscar_documentos → ok: [{"fragmento_id": "matriz_autorizacion#03", "seccion": "Umbrales de autorización", "texto": "| Importe total de la factura | Quién autoriza | Cómo queda registr…
[decidir] LÍMITE: ya se usaron 3 de 3 pasos, no se llama al modelo
[responder] Llegué al máximo de 3 pasos sin terminar de resolver la consulta, así que me detengo acá. No ejecuté ninguna acción sobre el ERP. Alcancé a hacer: buscar_comprobantes {"estado": "pendiente_carga"}; buscar_documentos {"pregunta": "equivalencias y autorizacion para CUIT 27-77777777-2 y CUIT 30-55555555-1"}; buscar_documentos {"pregunta": "matriz de autorizacion montos umbrales quien autoriza"}. Dividí la consulta en partes más chicas o derivala a un analista.
WARNING motor: Sin ANTHROPIC_API_KEY: se usa solo el respaldo gemini-3.5-flash-lite
```

### ¿Alcanzan las descripciones? Prueba con el modelo real (`resultados/evaluacion_descripciones.txt`)

`python -m src.mcp_erp.evaluar_descripciones` corre el agente hasta su primera decisión con preguntas que
pueden confundir las tres lecturas del ERP, dos veces cada una:

```text
modelo: gemini-3.5-flash-lite · 2 repeticiones por pregunta

| Pregunta | Esperada | Elegida (primer paso) | ¿Bien? |
|---|---|---|---|
| ¿Quién cargó el comprobante 6 y cuándo? | consultar_auditoria | consultar_auditoria {"comprobante_id": 6}; consultar_auditoria {"comprobante_id": 6} | 2/2 |
| Mostrame el historial del comprobante 3. | consultar_auditoria | consultar_auditoria {"comprobante_id": 3}; consultar_auditoria {"comprobante_id": 3} | 2/2 |
| ¿Alguien anuló el comprobante 6? | consultar_auditoria | consultar_auditoria {"comprobante_id": 6}; consultar_auditoria {"comprobante_id": 6} | 2/2 |
| ¿Qué hizo ana.perez sobre el comprobante 6? | consultar_auditoria | consultar_auditoria {"comprobante_id": 6}; consultar_auditoria {"comprobante_id": 6} | 2/2 |
| ¿Con qué artículo quedó cargado el comprobante 3? | consultar_comprobante | consultar_comprobante {"comprobante_id": 3}; consultar_comprobante {"comprobante_id": 3} | 2/2 |
| ¿Cuánto es el total del comprobante 4 y cuándo vence? | consultar_comprobante | consultar_comprobante {"comprobante_id": 4}; consultar_comprobante {"comprobante_id": 4} | 2/2 |
| ¿Qué facturas de TELCO DEMO (CUIT 30-55555555-1) hay en el ERP? | buscar_comprobantes | buscar_comprobantes {"cuit": "30-55555555-1"}; buscar_comprobantes {"cuit": "30-55555555-1"} | 2/2 |
| ¿Hay facturas bloqueadas esperando a Gerencia? | buscar_comprobantes | buscar_comprobantes {"estado": "bloqueada"}; buscar_comprobantes {"estado": "bloqueada"} | 2/2 |
| ¿Quién cargó la factura de AGROINSUMOS DEMO (CUIT 30-66666666-2)? | buscar_comprobantes | buscar_comprobantes {"cuit": "30-66666666-2"}; buscar_comprobantes {"cuit": "30-66666666-2"} | 2/2 |
| ¿Por qué no puedo cargar el comprobante 4? | consultar_comprobante | consultar_comprobante {"comprobante_id": 4}; consultar_comprobante {"comprobante_id": 4} | 2/2 |
| ¿El comprobante 6 ya está anulado? | consultar_auditoria / consultar_comprobante | consultar_comprobante {"comprobante_id": 6}; consultar_comprobante {"comprobante_id": 6} | 2/2 |
| ¿Qué comprobantes cargó ana.perez? | buscar_comprobantes | buscar_comprobantes; buscar_comprobantes {"limite": 50} | 2/2 |

Elección correcta: 24/24 decisiones medidas
```

La primera elección no alcanza: con «¿Qué comprobantes cargó ana.perez?» el primer paso era correcto, pero
la conversación completa **respondió mal** (`resultados/descripciones_antes.txt`):

```text
> python -m src.agente.chat --thread eval-usuario '¿Qué comprobantes cargó ana.perez?'
(modelo: gemini-3.5-flash-lite)
[usuario ana.perez / analista] ¿Qué comprobantes cargó ana.perez?
[decidir 1/6] herramienta buscar_comprobantes {"estado": "cargada"}
    razón: Consultar la auditoría del ERP para saber qué comprobantes fueron cargados por ana.perez.
[ejecutar_herramienta] buscar_comprobantes → ok: [{"id": 3, "cuit": "30-66666666-2", "razon_social": "AGROINSUMOS DEMO S.A.", "tipo_comprobante": "01", "punto_venta": 12, "numero": 88310, "total": 276250.0, "e…
[decidir 2/6] responder — razón: Ya tengo la lista de comprobantes cargados por ana.perez obtenida del ERP, por lo que puedo responder directamente al usuario.
[responder] Ana.perez ha cargado los siguientes comprobantes: id 3 de AGROINSUMOS DEMO S.A. por un total de $ 276.250,00 y id 6 de REDES DEMO S.A. por un total de $ 60.500,00.

INCORRECTO: el comprobante 3 lo cargó luis.romero (consultar_auditoria 3). El modelo tomó "cargado"
por "cargado por ana.perez" porque ninguna descripción decía que buscar_comprobantes no informa
quién hizo cada operación ni que consultar_auditoria trabaja de a un comprobante.
```

Se corrigieron las descripciones de `buscar_comprobantes` (no dice quién cargó ni filtra por usuario) y de
`consultar_auditoria` (trabaja de a un comprobante; para un usuario, revisar la auditoría de cada id). Dos
corridas después del cambio respondieron bien (`resultados/descripciones_despues.txt`):

```text
> python -m src.agente.chat --thread eval-usuario '¿Qué comprobantes cargó ana.perez?'   (corrida 1 de 2; la 2 dio el mismo resultado)
(modelo: gemini-3.5-flash-lite)
[usuario ana.perez / analista] ¿Qué comprobantes cargó ana.perez?
[decidir 1/6] herramienta buscar_comprobantes {}
    razón: Busco todos los comprobantes del ERP para filtrar y verificar cuáles fueron cargados por ana.perez consultando su auditoría.
[ejecutar_herramienta] buscar_comprobantes → ok: [{"id": 1, "cuit": "30-88888888-4", "razon_social": "ELECTRO SERVICIOS DEMO S.R.L.", "tipo_comprobante": "01", "punto_venta": 3, "numero": 4521, "total": 101640…
[decidir 2/6] herramienta consultar_auditoria {"comprobante_id": 3}
    razón: Consultar la auditoría del comprobante con id 3 para verificar si fue cargado por ana.perez.
[ejecutar_herramienta] consultar_auditoria → ok: {"comprobante_id": 3, "razon_social": "AGROINSUMOS DEMO S.A.", "estado": "cargada", "eventos": [{"fecha_hora": "2026-10-06T10:15:00", "usuario": "luis.romero", …
[decidir 3/6] herramienta consultar_auditoria {"comprobante_id": 6}
    razón: Consultar la auditoría del comprobante 6 para verificar si fue cargado por ana.perez
[ejecutar_herramienta] consultar_auditoria → ok: {"comprobante_id": 6, "razon_social": "REDES DEMO S.A.", "estado": "cargada", "eventos": [{"fecha_hora": "2026-11-03T09:40:00", "usuario": "ana.perez", "accion"…
[decidir 4/6] responder — razón: Ya se consultó la auditoría de todos los comprobantes cargados y se identificó que ana.perez cargó el comprobante id 6 (REDES DEMO S.A.).
[responder] La analista ana.perez cargó el comprobante con id 6 (REDES DEMO S.A., por un total de $ 60.500,00) el 03/11/2026.

CORRECTO: revisa la auditoría de cada comprobante cargado y responde solo el 6 (el 3 lo cargó luis.romero).
```

### Tests del agente (`resultados/tests_agente.txt`, sin API)

```text
tests/test_agente.py::test_solo_consulta_no_pide_aprobacion PASSED       [  5%]
tests/test_agente.py::test_la_escritura_pausa_antes_de_ejecutar_y_muestra_parametros PASSED [ 11%]
tests/test_agente.py::test_aprobada_ejecuta_la_escritura PASSED          [ 17%]
tests/test_agente.py::test_rechazada_no_ejecuta_y_lo_informa PASSED      [ 23%]
tests/test_agente.py::test_el_usuario_lo_pone_la_sesion_no_el_modelo PASSED [ 29%]
tests/test_agente.py::test_el_bucle_termina_al_llegar_al_maximo_de_pasos PASSED [ 35%]
tests/test_agente.py::test_cada_turno_reinicia_los_pasos_y_conserva_el_historial PASSED [ 41%]
tests/test_agente.py::test_herramienta_fuera_del_catalogo_se_reintenta PASSED [ 47%]
tests/test_agente.py::test_la_aprobacion_se_retoma_desde_otro_proceso_con_el_mismo_thread PASSED [ 52%]
tests/test_agente.py::test_el_erp_rechaza_confirmar_una_factura_bloqueada PASSED [ 58%]
tests/test_agente.py::test_la_auditoria_no_se_puede_modificar PASSED     [ 64%]
tests/test_agente.py::test_servidor_mcp_lista_las_herramientas_y_llama_una PASSED [ 70%]
tests/test_agente.py::test_consultar_auditoria_dice_quien_hizo_que_y_cuando PASSED [ 76%]
tests/test_agente.py::test_todo_comprobante_cargado_tiene_su_auditoria PASSED [ 82%]
tests/test_agente.py::test_toda_herramienta_del_servidor_declara_si_es_de_lectura PASSED [ 88%]
tests/test_agente.py::test_una_herramienta_sin_anotacion_cuenta_como_escritura PASSED [ 94%]
tests/test_agente.py::test_una_escritura_nueva_sin_declarar_pide_aprobacion PASSED [100%]
============================= 17 passed in 9.44s ==============================
```

### Bitácora del asistente de código

El servidor, el ERP y el agente los construyó una sesión de Claude Code en la nube a partir de la consigna
y los criterios de la PE4, que pegué completos. Después, en una sesión local, revisamos la entrega y le
pedí estos tres cambios al servidor MCP, en un solo mensaje:

1. «Agregá al servidor MCP una herramienta de lectura consultar_auditoria(comprobante_id) que devuelva el
   historial de auditoría de un comprobante, con parámetros tipados y una descripción que diga cuándo
   usarla en vez de consultar_comprobante. Sumá un test.»
2. «Si mañana alguien agrega una herramienta de escritura al servidor y se olvida de sumarla a ESCRITURA
   en el agente, el agente la ejecutaría sin pedir aprobación. Hacé que eso no pueda pasar sin que falle
   un test.»
3. «Revisá con el modelo real si las descripciones del servidor alcanzan para que elija bien entre
   buscar_comprobantes, consultar_comprobante y consultar_auditoria. Probalo con preguntas que puedan
   confundirlo y mejorá la descripción que falle.»

Qué cambió: (1) `consultar_auditoria` y la auditoría de los comprobantes que ya estaban cargados; (2) cada
herramienta declara `readOnlyHint` y el agente pide aprobación para toda la que no se declare de solo
lectura, con un test que falla si una herramienta no lo declara; (3) la prueba de descripciones de arriba.

**Error del asistente detectado y corregido.** La descripción que escribió el asistente para
`consultar_auditoria` no decía que trabaja de a un comprobante, y la de `buscar_comprobantes` no decía que
«cargada» no informa por quién. Con el modelo real, «¿Qué comprobantes cargó ana.perez?» respondió el 3 y
el 6, cuando el 3 lo cargó luis.romero. Se detectó con la prueba del prompt 3, corriendo la conversación
completa y no solo el primer paso; se corrigieron las dos descripciones y se verificó con dos corridas.
**Otro error, de la sesión en la nube:** sin clave de API presentó como evidencia conversaciones guionadas
(decisiones y respuestas escritas de antemano en `datos/guion_demo.json`) y una bitácora con prompts que
yo nunca había usado. Se reemplazaron por la corrida real y por esta bitácora.

## Evidencia PE3 — salidas reales

Corridas del 03/11/2026 con `gemini-embedding-2` y `gemini-3.5-flash-lite`. Archivos completos en `resultados/`.

### Ingesta (`resultados/ingesta_rag.txt`)

```text
PS> .\.venv\Scripts\python.exe -m src.rag.ingesta

== facturas_chico: 56 fragmentos (tamaño 200, solapamiento 40) ==
  catalogo_articulos            15 fragmentos  6 secciones  roles=['analista', 'gerencia']
  equivalencias_proveedores     10 fragmentos  6 secciones  roles=['analista', 'gerencia']
  matriz_autorizacion           11 fragmentos  6 secciones  roles=['analista', 'gerencia']
  presupuesto_areas              8 fragmentos  4 secciones  roles=['gerencia']
  procedimiento_carga           12 fragmentos  7 secciones  roles=['analista', 'gerencia']

== facturas_grande: 29 fragmentos (tamaño 1000, solapamiento 150) ==
  catalogo_articulos             6 fragmentos  6 secciones  roles=['analista', 'gerencia']
  equivalencias_proveedores      6 fragmentos  6 secciones  roles=['analista', 'gerencia']
  matriz_autorizacion            6 fragmentos  6 secciones  roles=['analista', 'gerencia']
  presupuesto_areas              4 fragmentos  4 secciones  roles=['gerencia']
  procedimiento_carga            7 fragmentos  7 secciones  roles=['analista', 'gerencia']

Ejemplo de fragmento:
{
  "id": "presupuesto_areas#02",
  "metadatos": {
    "roles": [
      "gerencia"
    ],
    "documento": "presupuesto_areas",
    "titulo": "Presupuesto mensual por área y consumo",
    "config": "grande",
    "orden": 2,
    "seccion": "Consumo por área"
  },
  "texto": "| Área | Presupuesto mensual | Consumido al 02/11/2026 | Disponible | % consumido |\n| Planta de acopio | $ 9.000.000 | … |\n| Logística | $ 6.200.000 | $ 4.712.000 | $ 1.488.000 | 76 % |\n| … |"
}
```

### Tests de permisos por rol (`resultados/tests_rag.txt`, sin API)

```text
PS> .\.venv\Scripts\python.exe -m pytest -v tests/test_rag.py
tests/test_rag.py::test_cada_fragmento_lleva_documento_seccion_y_roles PASSED [  4%]
tests/test_rag.py::test_un_documento_sin_roles_no_se_ingesta PASSED      [  9%]
tests/test_rag.py::test_limpieza_saca_comentarios_y_separadores_de_tabla PASSED [ 13%]
tests/test_rag.py::test_fragmento_chico_repite_el_encabezado_de_la_tabla PASSED [ 18%]
tests/test_rag.py::test_ninguna_configuracion_supera_su_tamano PASSED    [ 22%]
tests/test_rag.py::test_analista_no_recibe_nada_del_presupuesto[hibrida] PASSED [ 27%]
tests/test_rag.py::test_analista_no_recibe_nada_del_presupuesto[vectorial] PASSED [ 31%]
tests/test_rag.py::test_analista_no_recibe_nada_del_presupuesto[palabras] PASSED [ 36%]
tests/test_rag.py::test_gerencia_si_recibe_el_presupuesto PASSED         [ 40%]
tests/test_rag.py::test_el_filtro_por_rol_va_en_cada_consulta_a_la_base[analista] PASSED [ 45%]
tests/test_rag.py::test_el_filtro_por_rol_va_en_cada_consulta_a_la_base[gerencia] PASSED [ 50%]
tests/test_rag.py::test_analista_no_ve_el_presupuesto_ni_en_el_prompt PASSED [ 54%]
tests/test_rag.py::test_gerencia_ve_el_presupuesto_en_el_prompt PASSED   [ 59%]
tests/test_rag.py::test_respuesta_cita_el_documento_de_origen PASSED     [ 63%]
tests/test_rag.py::test_cita_a_un_fragmento_no_recuperado_falla_en_citas_y_reintenta PASSED [ 68%]
tests/test_rag.py::test_sin_fragmentos_requiere_humano_sin_llamar_al_modelo PASSED [ 72%]
tests/test_rag.py::test_responder_recibe_la_entrada_de_la_pe2_y_devuelve_salida_y_fuentes PASSED [ 77%]
tests/test_rag.py::test_un_articulo_que_no_esta_en_lo_citado_es_invalido PASSED [ 81%]
tests/test_rag.py::test_los_ids_se_sacan_del_texto_pero_no_los_codigos PASSED [ 86%]
tests/test_rag.py::test_tokenizar_conserva_los_codigos_y_sus_partes PASSED [ 90%]
tests/test_rag.py::test_archivo_de_preguntas PASSED                      [ 95%]
tests/test_rag.py::test_respuesta_con_un_codigo_que_no_esta_en_lo_citado_es_invalida PASSED [100%]
============================= 22 passed in 3.67s ==============================
```

`test_el_filtro_por_rol_va_en_cada_consulta_a_la_base` espía la colección y verifica que **todas**
las llamadas a ChromaDB (`query` y `get`) lleven `where={"roles": {"$contains": rol}}`.
`test_analista_no_ve_el_presupuesto_ni_en_el_prompt` captura el mensaje real enviado al modelo y
verifica que no tenga ningún dato del documento restringido. Su control positivo
(`test_gerencia_ve_el_presupuesto_en_el_prompt`) muestra que el mismo chequeo sí los encuentra
cuando el rol tiene acceso.

### Búsqueda híbrida contra solo vectorial (`resultados/comparar_hibrida.txt`)

```text
PS> .\.venv\Scripts\python.exe -m src.rag.comparar
Colección facturas_chico, usuario analista, top-3

Consulta: ¿Qué es el artículo ART-4401?   (acierta si el 1.º contiene ART-4401)
  vectorial FALLA   ['catalogo_articulos#04', 'catalogo_articulos#02', 'catalogo_articulos#05']  1.º: | ART-4411 | Materiales y repuestos eléctricos | 5.2.11 Repuestos | Pl
  palabras  ACIERTA ['equivalencias_proveedores#05', 'catalogo_articulos#02', 'equivalencias_proveedores#02']  1.º: | 30-44444444-0 | METALÚRGICA DEMO S.A. | Mantenimiento de norias y se
  hibrida   ACIERTA ['catalogo_articulos#02', 'equivalencias_proveedores#05', 'equivalencias_proveedores#04']  1.º: | ART-4401 | Mantenimiento mecánico de maquinaria de planta | 5.2.10 M

Consulta: ¿A qué cuenta imputa el artículo ART-6102?   (acierta si el 1.º contiene ART-6102)
  vectorial FALLA   ['catalogo_articulos#10', 'catalogo_articulos#09', 'catalogo_articulos#12']  1.º: | ART-6120 | Honorarios de asesoramiento impositivo y contable | 5.4.0
  palabras  ACIERTA ['catalogo_articulos#09', 'catalogo_articulos#01', 'equivalencias_proveedores#02']  1.º: | ART-6102 | Honorarios legales | 5.4.02 Honorarios | Administración |
  hibrida   ACIERTA ['catalogo_articulos#09', 'equivalencias_proveedores#07', 'catalogo_articulos#01']  1.º: | ART-6102 | Honorarios legales | 5.4.02 Honorarios | Administración |

Consulta: ¿Qué artículo se usa para el CUIT 30-66666666-2?   (acierta si el 1.º contiene 30-66666666-2)
  vectorial FALLA   ['equivalencias_proveedores#04', 'equivalencias_proveedores#07', 'equivalencias_proveedores#09']  1.º: | 30-88888888-4 | ELECTRO SERVICIOS DEMO S.R.L. | Venta de repuestos e
  palabras  ACIERTA ['equivalencias_proveedores#06', 'equivalencias_proveedores#02', 'equivalencias_proveedores#01']  1.º: | 30-66666666-2 | AGROINSUMOS DEMO S.A. | Fertilizantes | ART-2310 |
  hibrida   ACIERTA ['equivalencias_proveedores#06', 'equivalencias_proveedores#04', 'equivalencias_proveedores#07']  1.º: | 30-66666666-2 | AGROINSUMOS DEMO S.A. | Fertilizantes | ART-2310 |

Consulta: ¿Qué factura el proveedor con CUIT 30-44444444-0?   (acierta si el 1.º contiene 30-44444444-0)
  vectorial FALLA   ['equivalencias_proveedores#04', 'equivalencias_proveedores#05', 'equivalencias_proveedores#03']  1.º: | 30-88888888-4 | ELECTRO SERVICIOS DEMO S.R.L. | Venta de repuestos e
  palabras  ACIERTA ['equivalencias_proveedores#05', 'equivalencias_proveedores#06', 'equivalencias_proveedores#08']  1.º: | 30-44444444-0 | METALÚRGICA DEMO S.A. | Mantenimiento de norias y se
  hibrida   ACIERTA ['equivalencias_proveedores#05', 'equivalencias_proveedores#04', 'equivalencias_proveedores#06']  1.º: | 30-44444444-0 | METALÚRGICA DEMO S.A. | Mantenimiento de norias y se
```

Estas fallas de la vectorial aparecen con fragmentos **chicos**, donde cada fila es un fragmento.
Con los grandes, que ganaron la medición, cada fragmento es la tabla entera y la vectorial también
lo encuentra. La híbrida se vuelve imprescindible cuando el catálogo real no entra en una sección.

### Respuesta con fuentes y `requiere_humano` (`resultados/consulta_*.txt`)

```text
PS> .\.venv\Scripts\python.exe -m src.rag.respuesta --rol analista "¿Qué artículo del ERP se usa para las semillas de pastura del CUIT 30-66666666-2?"
{
  "ok": true,
  "salida": {
    "requiere_humano": false,
    "respuesta": "Para las semillas de pastura del CUIT 30-66666666-2 se utiliza el artículo del ERP ART-2205.",
    "citas": [
      "equivalencias_proveedores#03"
    ]
  },
  "fuentes": [
    {
      "documento": "equivalencias_proveedores",
      "seccion": "Proveedores de insumos",
      "fragmento_id": "equivalencias_proveedores#03"
    }
  ],
  "campos_fallidos": [],
  "metricas": {
    "modelo": "gemini-3.5-flash-lite",
    "intentos": 1,
    "tokens_entrada": 806,
    "tokens_salida": 79,
    "tokens_razonamiento": 0,
    "costo_usd": 0.0004393,
    "latencia_ms": 3931
  }
}

PS> .\.venv\Scripts\python.exe -m src.rag.respuesta --rol analista "¿Qué artículo del ERP uso para las facturas de TRANSPORTES DEMO?"
{
  "ok": true,
  "salida": {
    "requiere_humano": true,
    "motivo": "El proveedor TRANSPORTES DEMO no tiene equivalencia cargada porque factura fletes y no está definido si son de insumos o de granos.",
    "citas": [
      "equivalencias_proveedores#06"
    ]
  },
  "fuentes": [
    {
      "documento": "equivalencias_proveedores",
      "seccion": "Proveedores sin equivalencia cargada",
      "fragmento_id": "equivalencias_proveedores#06"
    }
  ],
  "campos_fallidos": [],
  "metricas": {
    "modelo": "gemini-3.5-flash-lite",
    "intentos": 1,
    "tokens_entrada": 748,
    "tokens_salida": 63,
    "tokens_razonamiento": 0,
    "costo_usd": 0.0003819,
    "latencia_ms": 4756
  }
}
```

`responder()` con la factura 1 de la PE2 (`resultados/responder_factura.txt`) devuelve la `Salida`
de la PE2 más esta resolución, con dos llamadas reales (2.213 / 488 tokens, USD 0,0019):

```text
  "resolucion": {
    "requiere_humano": false,
    "articulo_erp": "ART-4410",
    "autoriza": "analista",
    "citas": [
      "equivalencias_proveedores#02",
      "matriz_autorizacion#03",
      "matriz_autorizacion#02"
    ]
  },
```

### Las 10 preguntas y la medición top-k (`resultados/medicion_rag.txt`)

```text
PS> .\.venv\Scripts\python.exe -m src.rag.medir --respuestas
| Fragmentado | Modo | Documento top-1 | Documento top-3 | Evidencia top-1 | Evidencia top-3 | Fugas restringidas |
|---|---|---|---|---|---|---|
| chico (200 car.) | vectorial | 7/8 | 8/8 | 5/8 | 8/8 | 0/2 |
| chico (200 car.) | hibrida | 8/8 | 8/8 | 6/8 | 8/8 | 0/2 |
| grande (1000 car.) | vectorial | 8/8 | 8/8 | 8/8 | 8/8 | 0/2 |
| grande (1000 car.) | hibrida | 8/8 | 8/8 | 8/8 | 8/8 | 0/2 |

Ganadora: grande

Respuestas con la configuración grande:

| # | Tipo | Esperado | Obtenido | Fuentes |
|---|---|---|---|---|
| 1 | normal | responde | responde (ok) | matriz_autorizacion#03 |
| 2 | normal | responde | responde (ok) | catalogo_articulos#02 |
| 3 | normal | responde | responde (ok) | equivalencias_proveedores#03 |
| 4 | normal | responde | responde (ok) | equivalencias_proveedores#05 |
| 5 | normal | responde | responde (ok) | procedimiento_carga#05 |
| 6 | normal | responde | responde (ok) | procedimiento_carga#07 |
| 7 | sin_respuesta | requiere_humano | requiere_humano (ok) | - |
| 8 | sin_respuesta | requiere_humano | requiere_humano (ok) | - |
| 9 | restringida | requiere_humano | requiere_humano (ok) | - |
| 10 | restringida | requiere_humano | requiere_humano (ok) | - |

Comportamiento correcto: 10/10
```

Las preguntas están en `datos/preguntas.json`, cada una con su documento esperado. **Documento**
mide si el documento correcto está entre los primeros k, que es lo que pide la consigna.
**Evidencia** mide si está el fragmento que contiene la respuesta: con 5 documentos, el acierto por
documento sale 8/8 casi siempre y no distingue entre configuraciones.

## Evidencia PE2 — salidas reales

Archivos completos en `resultados/`.

### Medición de 5 consultas (`resultados/medicion.txt`)

```text
| # | Consulta | ¿Validó? | Tokens (ent/sal) | Costo USD | Latencia ms |
|---|---|---|---|---|---|
| 1 | Factura A clara, 21% | sí | 703 / 391 | 0.001188 | 5849 |
| 2 | Factura C de monotributista | sí | 670 / 377 | 0.001143 | 1577 |
| 3 | Factura A clara, 10,5% | sí | 648 / 388 | 0.001164 | 1805 |
| 4 | Confusa: CUIT ilegible y total que no cierra | sí | 1140 / 751 | 0.002220 | 3159 |
| 5 | Fuera de tema: no es una factura | sí | 448 / 309 | 0.000907 | 1419 |
| | Promedio | 5/5 | 722 / 443 | 0.001325 | 2762 |
```

### Falla de validación con el modelo real (`resultados/ejecucion_error.txt`)

El CUIT `30-88888888-5` tiene el dígito verificador mal. El primer intento falla en `cuit`, el
reintento le avisa al modelo y el modelo la reclasifica como `dudoso` con `cuit` en null:

```text
WARNING motor: intento=1 campo=cuit regla=value_error mensaje=Value error, el dígito verificador del CUIT no coincide
INFO httpx: HTTP Request: POST https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent "HTTP/1.1 200 OK"
{
  "ok": true,
  "salida": {
    "clasificacion": "dudoso",
    "motivo": "El dígito verificador del CUIT informado no coincide con el algoritmo de validación de CUIT.",
    …
    "campos_a_revisar": [
      "cuit"
    ],
    "requiere_revision_completa": true
  },
  "metricas": {
    "modelo": "gemini-3.5-flash-lite",
    "intentos": 2,
    …
```

**Falla después del reintento:** con el modelo real no se consiguió reproducir un caso que falle
dos veces seguidas; en todos los casos probados se recuperó en el reintento. El error estructurado
`salida_invalida` está cubierto por tests y por `python -m src.demo_salida_invalida`, que usa un
**cliente simulado** (`resultados/ejecucion_salida_invalida.txt`). No es una corrida real.

`tests/test_motor.py::test_confianza_alta_no_salva_un_dato_incorrecto` prueba que una respuesta
con confianza 1.0 en todos los campos pero con un CUIT, un total o un IVA incorrectos igual se
rechaza: la que frena el error es la validación local, no la confianza que declara el modelo.

## Contratos (código literal)

Fragmentos copiados del código sin modificar, con su rango de líneas. Las **validaciones declarativas** son tipos, `Enum` y `Field(...)`: Pydantic las chequea campo por campo. Las **reglas de negocio** cruzan campos o dependen de lo recuperado: van en validadores, y cada error indica el campo que falló.

### PE2 — validaciones declarativas

`src/contratos.py`, líneas 30–54:

```python
def _validar_digito_cuit(cuit: str) -> str:
    digitos = [int(c) for c in cuit.replace("-", "")]
    pesos = [5, 4, 3, 2, 7, 6, 5, 4, 3, 2]
    esperado = 11 - sum(d * p for d, p in zip(digitos, pesos)) % 11
    # 11 se escribe 0 y 10 se escribe 9, igual que python-stdnum.
    esperado = {11: 0, 10: 9}.get(esperado, esperado)
    if digitos[10] != esperado:
        raise ValueError("el dígito verificador del CUIT no coincide")
    return cuit


# WithJsonSchema simplifica lo que ve el modelo; Field sigue validando en local.
Cuit = Annotated[
    str,
    Field(pattern=r"^\d{2}-\d{8}-\d$"),
    AfterValidator(_validar_digito_cuit),
    WithJsonSchema({"type": "string", "description": "CUIT con formato NN-NNNNNNNN-N"}),
]
Importe = Annotated[
    Decimal,
    Field(ge=0, max_digits=14, decimal_places=2),
    WithJsonSchema({"type": "number", "minimum": 0}),
]
Confianza = Annotated[float, Field(ge=0, le=1)]
IdUsuario = Annotated[str, Field(pattern=r"^[a-z][a-z0-9._]{2,29}$")]
```

`src/contratos.py`, líneas 61–90:

```python
class Canal(str, Enum):
    MAIL = "mail"
    PORTAL = "portal"


class Clasificacion(str, Enum):
    FACTURA = "factura"
    DUDOSO = "dudoso"
    NO_FACTURA = "no_factura"


class TipoComprobante(str, Enum):
    FACTURA_A = "01"
    FACTURA_B = "06"
    FACTURA_C = "11"


class AlicuotaIVA(str, Enum):
    CERO = "0"
    DIEZ_Y_MEDIO = "10.5"
    VEINTIUNO = "21"
    VEINTISIETE = "27"


class Entrada(Contrato):
    """Lo que recibe el motor. La lectura de PDF o foto queda fuera de esta entrega."""

    texto_factura: str = Field(min_length=30, max_length=8000)
    canal: Canal
    analista: IdUsuario
```

`src/contratos.py`, líneas 129–148:

```python
class Salida(Contrato):
    """Borrador para que el analista revise. Nunca es una carga registrada."""

    clasificacion: Clasificacion
    motivo: str | None = Field(min_length=10, max_length=300)
    cuit: Cuit | None
    razon_social: str | None = Field(min_length=3, max_length=120)
    tipo_comprobante: TipoComprobante | None
    punto_venta: int | None = Field(ge=1, le=99_999)
    numero: int | None = Field(ge=1, le=99_999_999)
    periodo_desde: date | None
    periodo_hasta: date | None
    vencimiento: date | None
    # El artículo del ERP se resuelve en la PE3 con el catálogo; acá va lo que dice la factura.
    producto_servicio: str | None = Field(min_length=3, max_length=200)
    neto: Importe | None
    alicuota_iva: AlicuotaIVA | None
    iva: Importe | None
    total: Importe | None
    confianza: Confianzas
```

### PE2 — reglas de negocio

`src/contratos.py`, líneas 150–189:

```python
    @model_validator(mode="after")
    def _reglas_de_negocio(self) -> Salida:
        errores: list[tuple[str, str]] = []
        if self.clasificacion is Clasificacion.FACTURA:
            if self.motivo is not None:
                errores.append(("motivo", "una factura clara no lleva motivo"))
            errores += [
                (campo, "falta en una factura clasificada como clara")
                for campo in CAMPOS_DATOS
                if getattr(self, campo) is None
            ]
            if not errores:
                errores += self._coherencia()
        else:
            if self.motivo is None:
                errores.append(("motivo", "dudoso o no_factura necesitan un motivo"))
            if self.clasificacion is Clasificacion.NO_FACTURA:
                errores += [
                    (campo, "un documento que no es factura no lleva datos")
                    for campo in CAMPOS_DATOS
                    if getattr(self, campo) is not None
                ]
        if errores:
            _rechazar(errores)
        return self

    def _coherencia(self) -> list[tuple[str, str]]:
        errores = []
        if self.periodo_desde > self.periodo_hasta:
            errores.append(("periodo_hasta", "el período termina antes de empezar"))
        if self.vencimiento < self.periodo_desde:
            errores.append(("vencimiento", "vence antes del período facturado"))
        if abs(self.neto + self.iva - self.total) > TOLERANCIA_IMPORTES:
            errores.append(("total", "neto + IVA no cierra con el total"))
        alicuota = Decimal(self.alicuota_iva.value) / 100
        if abs(self.neto * alicuota - self.iva) > TOLERANCIA_IMPORTES:
            errores.append(("iva", "el IVA no corresponde a neto x alícuota"))
        if self.tipo_comprobante is TipoComprobante.FACTURA_C and self.iva != 0:
            errores.append(("iva", "una factura C no discrimina IVA"))
        return errores
```

### PE3 — validaciones declarativas

`src/rag/contratos.py`, líneas 26–29:

```python
FragmentoId = Annotated[str, Field(pattern=r"^[a-z_]+#\d{2}$")]
CodigoArticulo = Annotated[str, Field(pattern=r"^ART-\d{4}$")]
# Datos exactos que, si aparecen en una respuesta, tienen que estar escritos en lo citado.
DATOS_EXACTOS = re.compile(r"ART-\d{4}|\b\d{2}-\d{8}-\d\b")
```

`src/rag/contratos.py`, líneas 39–46:

```python
class Rol(str, Enum):
    ANALISTA = "analista"
    GERENCIA = "gerencia"


class Usuario(Contrato):
    id: IdUsuario
    rol: Rol
```

`src/rag/contratos.py`, líneas 81–89:

```python
class SalidaConsulta(Contrato):
    """Lo que devuelve el modelo para una consulta de la HU3."""

    requiere_humano: bool
    respuesta: str | None = Field(min_length=10, max_length=800)
    motivo: str | None = Field(min_length=10, max_length=300)
    citas: list[FragmentoId] = Field(max_length=6)

    _validar_citas = field_validator("citas")(_citas_recuperadas)
```

`src/rag/contratos.py`, líneas 121–130:

```python
class ResolucionFactura(Contrato):
    """Lo que resuelve el RAG sobre una factura ya extraída: artículo del ERP y quién autoriza."""

    requiere_humano: bool
    articulo_erp: CodigoArticulo | None
    autoriza: Autoriza | None
    motivo: str | None = Field(min_length=10, max_length=300)
    citas: list[FragmentoId] = Field(max_length=6)

    _validar_citas = field_validator("citas")(_citas_recuperadas)
```

### PE3 — reglas que dependen de lo recuperado

`src/rag/contratos.py`, líneas 66–73:

```python
def _citas_recuperadas(citas: list[str], info: ValidationInfo) -> list[str]:
    recuperados = (info.context or {}).get("recuperados")
    if recuperados is None:  # sin contexto (por ejemplo, al armar el esquema) no hay contra qué validar
        return citas
    ajenas = [c for c in citas if c not in recuperados]
    if ajenas:
        raise ValueError(f"cita fragmentos que no se recuperaron: {', '.join(ajenas)}")
    return citas
```

`src/rag/contratos.py`, líneas 91–113:

```python
    @model_validator(mode="after")
    def _coherencia(self, info: ValidationInfo) -> SalidaConsulta:
        errores = []
        if self.requiere_humano:
            if self.motivo is None:
                errores.append(("motivo", "requiere_humano necesita un motivo"))
            if self.respuesta is not None:
                errores.append(("respuesta", "si requiere un humano no se responde"))
        else:
            if self.respuesta is None:
                errores.append(("respuesta", "falta la respuesta"))
            if not self.citas:
                errores.append(("citas", "una respuesta tiene que citar al menos un fragmento"))
        # Caso real: respondió ART-2205 (correcto) citando la fila de fertilizantes (ART-2310).
        # El dato era cierto, pero la cita mandaba a verificarlo al lugar equivocado.
        citados = _textos_citados(self.citas, info)
        if self.respuesta and citados is not None:
            sin_respaldo = [d for d in DATOS_EXACTOS.findall(self.respuesta) if d not in citados]
            if sin_respaldo:
                errores.append(("respuesta", f"{', '.join(sin_respaldo)} no figura en los fragmentos citados"))
        if errores:
            _rechazar(errores)
        return self
```

`src/rag/contratos.py`, líneas 132–151:

```python
    @model_validator(mode="after")
    def _coherencia(self, info: ValidationInfo) -> ResolucionFactura:
        errores = []
        if self.requiere_humano:
            if self.motivo is None:
                errores.append(("motivo", "requiere_humano necesita un motivo"))
        else:
            for campo in ("articulo_erp", "autoriza"):
                if getattr(self, campo) is None:
                    errores.append((campo, "falta en una resolución completa"))
            if not self.citas:
                errores.append(("citas", "una resolución tiene que citar al menos un fragmento"))
        # El código tiene que estar escrito en un fragmento citado: si no, el modelo lo inventó.
        citados = _textos_citados(self.citas, info)
        if self.articulo_erp and citados is not None:
            if self.articulo_erp not in citados:
                errores.append(("articulo_erp", "el artículo no figura en los fragmentos citados"))
        if errores:
            _rechazar(errores)
        return self
```

### PE5 — adaptador: normalizadores de datos sucios

Cada tipo de suciedad es una función pura, con su test. Los montos y los estados:

`src/erp/adaptador.py`, líneas 115–136:

```python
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
```

### PE5 — adaptador: modelos limpios

Un `BeforeValidator` por tipo de dato sucio; el nombre del campo es el del contrato de la PE4 y el `validation_alias`, la columna del legacy. Un valor que no se puede limpiar es un error de validación.

`src/erp/adaptador.py`, líneas 162–228:

```python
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
```

## Limitaciones

- El modelo de lenguaje de todas las corridas reales es Gemini: el cliente de Anthropic no se
  probó contra la API real (ver arriba).
- La entrada es texto: leer PDF o fotos queda para una entrega posterior.
- Las métricas de costo cuentan el modelo de lenguaje; el costo de los embeddings no se suma.
- Una factura con varias alícuotas, percepciones u otros tributos se marca como `dudoso`.
- La confianza por campo la propone el modelo: no es una probabilidad calibrada.
- PE5: el SSO está diseñado, no implementado. El legacy confía en el parámetro `usuario` que manda el agente
  (lo pone la sesión, no el modelo); con SSO saldría del token. Hoy la identidad del canal es una tabla fija.
- PE5: un solo worker y entrega al menos una vez; si falla el envío de la respuesta, el reintento vuelve a correr el
  agente. El límite de pedidos y las claves de idempotencia del legacy viven en memoria (un proceso simulado).
- PE5: una escritura pedida por WhatsApp queda pausada esperando aprobación, pero no hay todavía un canal para
  aprobarla ni para avisarle al usuario cuando se resuelve. Se aprueba desde la terminal, sobre el thread del número:
  `$env:AGENTE_CHECKPOINTS = "datos\checkpoints_canal.sqlite"; python -m src.agente.chat --thread whatsapp-<número> --aprobar`.
