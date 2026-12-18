"""Configuracion leida de variables de entorno, validada una sola vez al arrancar."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


class ConfigError(ValueError):
    """Falta una variable obligatoria o tiene un valor invalido."""


@dataclass(frozen=True, slots=True)
class Settings:
    turso_url: str
    turso_token: str
    keep_datasets: int = 2
    max_drop_ratio: float = 0.10
    min_npcs: int = 1000
    min_coordinate_ratio: float = 0.95
    image_full_refresh_days: int = 30
    staging_lock_hours: int = 3
    generate_timeout_minutes: int = 90
    work_dir: Path = Path("/tmp/tibia-pipeline")

    def __post_init__(self) -> None:
        if self.keep_datasets < 1:
            raise ConfigError("KEEP_DATASETS debe ser >= 1")
        for name in ("max_drop_ratio", "min_coordinate_ratio"):
            value = getattr(self, name)
            if not 0.0 <= value <= 1.0:
                raise ConfigError(f"{name.upper()} debe estar entre 0 y 1")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, *, require_turso: bool = True) -> Settings:
        env = os.environ if env is None else env
        url = env.get("TURSO_DATABASE_URL", "").strip()
        token = env.get("TURSO_WRITE_TOKEN", "").strip()
        if require_turso and (not url or not token):
            raise ConfigError("TURSO_DATABASE_URL y TURSO_WRITE_TOKEN son obligatorias")

        def _int(key: str, default: int) -> int:
            raw = env.get(key)
            try:
                return default if raw in (None, "") else int(raw)
            except ValueError as e:
                raise ConfigError(f"{key} debe ser un entero") from e

        def _float(key: str, default: float) -> float:
            raw = env.get(key)
            try:
                return default if raw in (None, "") else float(raw)
            except ValueError as e:
                raise ConfigError(f"{key} debe ser un numero") from e

        return cls(
            turso_url=normalize_turso_url(url) if url else "",
            turso_token=token,
            keep_datasets=_int("KEEP_DATASETS", 2),
            max_drop_ratio=_float("MAX_DROP_RATIO", 0.10),
            min_npcs=_int("MIN_NPCS", 1000),
            min_coordinate_ratio=_float("MIN_COORDINATE_RATIO", 0.95),
            image_full_refresh_days=_int("IMAGE_FULL_REFRESH_DAYS", 30),
            staging_lock_hours=_int("STAGING_LOCK_HOURS", 3),
            generate_timeout_minutes=_int("GENERATE_TIMEOUT_MINUTES", 90),
            work_dir=Path(env.get("WORK_DIR") or "/tmp/tibia-pipeline"),
        )


def normalize_turso_url(url: str) -> str:
    """La HTTP API de Turso usa https:// donde la CLI muestra libsql://."""
    url = url.rstrip("/")
    for scheme in ("libsql://", "wss://", "ws://", "http://"):
        if url.startswith(scheme):
            return "https://" + url[len(scheme):]
    if not url.startswith("https://"):
        raise ConfigError("TURSO_DATABASE_URL debe empezar con libsql:// o https://")
    return url
