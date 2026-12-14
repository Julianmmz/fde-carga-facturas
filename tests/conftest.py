"""Fixtures compartidas: el legacy (Tango simulado) levantado de verdad por HTTP."""

import secrets

import pytest

from src.legacy.app import app as legacy_app
from src.servidor_local import servidor_local


@pytest.fixture
def credenciales_legacy(monkeypatch):
    """Secretos de prueba, nuevos en cada test: nada queda escrito en el código ni en el repo."""
    valores = {
        "LEGACY_JWT_SECRET": secrets.token_hex(32),
        "LEGACY_CLIENT_SECRET": secrets.token_hex(16),
        "LEGACY_GERENCIA_SECRET": secrets.token_hex(16),
    }
    for nombre, valor in valores.items():
        monkeypatch.setenv(nombre, valor)
    return valores


@pytest.fixture
def legacy(credenciales_legacy, monkeypatch):
    """Legacy en un puerto libre. LEGACY_URL queda en el entorno para los procesos hijos (servidor MCP)."""
    with servidor_local(legacy_app) as servidor:
        monkeypatch.setenv("LEGACY_URL", servidor.url)
        yield servidor
