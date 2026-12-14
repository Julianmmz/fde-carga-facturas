"""Cola persistente de eventos del webhook, en SQLite. La clave primaria es el event_id.

Que la cola y la deduplicación sean la misma tabla es a propósito: un INSERT OR IGNORE decide en
una sola operación atómica si el evento es nuevo, así que dos entregas simultáneas del mismo
mensaje no pueden encolarse las dos.

Persistente y no en memoria porque el webhook responde 200 antes de procesar: si el proceso se
cae en el medio, Meta no reenvía (ya recibió el 200) y el mensaje se perdería. Al arrancar, lo que
quedó "procesando" vuelve a "pendiente".

Estados: pendiente → procesando → hecho | fallido (después de MAX_INTENTOS).
"""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

MAX_INTENTOS = 3

ESQUEMA = """
CREATE TABLE IF NOT EXISTS eventos (
    event_id TEXT PRIMARY KEY,
    recibido_en REAL NOT NULL,
    phone_number_id TEXT NOT NULL,
    wa_id TEXT NOT NULL,
    nombre TEXT,
    tipo TEXT NOT NULL,
    texto TEXT,
    estado TEXT NOT NULL DEFAULT 'pendiente',
    intentos INTEGER NOT NULL DEFAULT 0,
    respuesta TEXT,
    traza TEXT,
    error TEXT
);
"""


@dataclass(frozen=True)
class Evento:
    event_id: str  # el id del mensaje de WhatsApp (wamid…)
    phone_number_id: str  # número de la empresa que recibió el mensaje: desde ahí se responde
    wa_id: str  # quién lo mandó
    nombre: str | None
    tipo: str  # text, image, audio…
    texto: str | None
    timestamp: int  # segundos Unix, tal como viene en el mensaje


class Cola:
    def __init__(self, ruta: Path):
        self.ruta = Path(ruta)
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conectar()) as con, con:
            con.executescript(ESQUEMA)
            con.execute("UPDATE eventos SET estado = 'pendiente' WHERE estado = 'procesando'")

    def _conectar(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.ruta, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    def encolar(self, evento: Evento) -> bool:
        """True si el evento es nuevo; False si ese event_id ya había llegado (no se encola)."""
        with closing(self._conectar()) as con, con:
            cursor = con.execute(
                "INSERT OR IGNORE INTO eventos (event_id, recibido_en, phone_number_id, wa_id, nombre, tipo, texto)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (evento.event_id, time.time(), evento.phone_number_id, evento.wa_id, evento.nombre, evento.tipo, evento.texto),
            )
            return cursor.rowcount == 1

    def tomar(self) -> sqlite3.Row | None:
        """Pasa el pendiente más viejo a 'procesando' y lo devuelve, en una sola sentencia."""
        with closing(self._conectar()) as con, con:
            return con.execute(
                "UPDATE eventos SET estado = 'procesando', intentos = intentos + 1"
                " WHERE event_id = (SELECT event_id FROM eventos WHERE estado = 'pendiente' ORDER BY recibido_en LIMIT 1)"
                " RETURNING *"
            ).fetchone()

    def terminar(self, event_id: str, respuesta: str, traza: str = "") -> None:
        with closing(self._conectar()) as con, con:
            con.execute("UPDATE eventos SET estado = 'hecho', respuesta = ?, traza = ? WHERE event_id = ?",
                        (respuesta, traza, event_id))

    def fallar(self, event_id: str, error: str) -> None:
        with closing(self._conectar()) as con, con:
            con.execute(
                "UPDATE eventos SET error = ?, estado = CASE WHEN intentos >= ? THEN 'fallido' ELSE 'pendiente' END"
                " WHERE event_id = ?", (error, MAX_INTENTOS, event_id),
            )

    def evento(self, event_id: str) -> dict | None:
        with closing(self._conectar()) as con:
            fila = con.execute("SELECT * FROM eventos WHERE event_id = ?", (event_id,)).fetchone()
        return dict(fila) if fila else None

    def contar(self, estado: str | None = None) -> int:
        with closing(self._conectar()) as con:
            if estado:
                return con.execute("SELECT COUNT(*) FROM eventos WHERE estado = ?", (estado,)).fetchone()[0]
            return con.execute("SELECT COUNT(*) FROM eventos").fetchone()[0]
