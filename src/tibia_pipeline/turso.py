"""Cliente minimo de la HTTP API de Turso (POST /v2/pipeline).

Referencia: https://docs.turso.tech/sdk/http/reference
"""
from __future__ import annotations

import base64
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import requests

log = logging.getLogger(__name__)

SqlValue = None | int | float | str | bytes


@dataclass(frozen=True, slots=True)
class Statement:
    sql: str
    args: tuple[SqlValue, ...] = ()


@dataclass(frozen=True, slots=True)
class ResultSet:
    columns: tuple[str, ...]
    rows: tuple[tuple[SqlValue, ...], ...]
    affected_rows: int = 0

    def dicts(self) -> list[dict[str, SqlValue]]:
        return [dict(zip(self.columns, r, strict=True)) for r in self.rows]


class TursoError(RuntimeError):
    pass


class SqlExecutor(Protocol):
    """Lo que necesita el repositorio. Turso en produccion, sqlite3 en los tests."""

    def execute_many(self, statements: Sequence[Statement]) -> list[ResultSet]: ...


def encode(value: SqlValue) -> dict[str, Any]:
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "integer", "value": str(int(value))}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, bytes):
        return {"type": "blob", "base64": base64.b64encode(value).decode()}
    if isinstance(value, str):
        return {"type": "text", "value": value}
    raise TypeError(f"tipo no soportado: {type(value).__name__}")


def decode(cell: dict[str, Any]) -> SqlValue:
    kind = cell.get("type")
    if kind == "null":
        return None
    if kind == "integer":
        return int(cell["value"])
    if kind == "float":
        return float(cell["value"])
    if kind == "blob":
        return base64.b64decode(cell["base64"])
    return cell.get("value")


class TursoClient:
    """Cada llamada es una peticion HTTP: las sentencias corren en orden sobre una conexion y se cierra.

    Las sentencias de una peticion NO son una transaccion: si una falla, las demas pueden haberse aplicado.
    Por eso el cambio de version es una sola sentencia (ver DatasetRepository.activate) y una carga a
    medias se queda en 'staging', donde el backend nunca lee.
    """

    def __init__(
        self,
        url: str,
        token: str,
        session: requests.Session | None = None,
        *,
        timeout: float = 60,
        max_retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._endpoint = url.rstrip("/") + "/v2/pipeline"
        self._session = session or requests.Session()
        self._session.headers.update({"Authorization": f"Bearer {token}"})
        self._timeout = timeout
        self._max_retries = max_retries
        self._sleep = sleep

    def execute_many(self, statements: Sequence[Statement]) -> list[ResultSet]:
        if not statements:
            return []
        body = {
            "requests": [
                {"type": "execute", "stmt": {"sql": s.sql, "args": [encode(a) for a in s.args]}} for s in statements
            ]
            + [{"type": "close"}]
        }
        data = self._post(body)
        out: list[ResultSet] = []
        for stmt, res in zip(statements, data.get("results", []), strict=False):
            if res.get("type") != "ok":
                msg = (res.get("error") or {}).get("message", res)
                raise TursoError(f"{msg} | SQL: {stmt.sql[:200]}")
            result = (res.get("response") or {}).get("result")
            if result is None:  # respuesta a 'close'
                continue
            out.append(
                ResultSet(
                    columns=tuple(c.get("name") or "" for c in result.get("cols", [])),
                    rows=tuple(tuple(decode(c) for c in row) for row in result.get("rows", [])),
                    affected_rows=int(result.get("affected_row_count", 0)),
                )
            )
        if len(out) != len(statements):
            raise TursoError(f"Turso devolvio {len(out)} resultados para {len(statements)} sentencias")
        return out

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        delay = 2.0
        for attempt in range(1, self._max_retries + 1):
            try:
                r = self._session.post(self._endpoint, json=body, timeout=self._timeout)
            except (requests.ConnectionError, requests.Timeout) as e:
                reason = str(e)
            else:
                if r.status_code in (401, 403):
                    raise TursoError("Turso rechazo el token (revisa TURSO_WRITE_TOKEN)")
                if r.status_code < 500 and r.status_code != 429:
                    if r.status_code >= 400:
                        raise TursoError(f"Turso HTTP {r.status_code}: {r.text[:300]}")
                    return r.json()
                reason = f"HTTP {r.status_code}"
            if attempt == self._max_retries:
                raise TursoError(f"Turso no respondio tras {attempt} intentos: {reason}")
            log.warning("Turso: %s, reintento %d en %.0fs", reason, attempt, delay)
            self._sleep(delay)
            delay *= 2
        raise AssertionError("unreachable")
