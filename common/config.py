"""Load and validate configuration from environment variables and ``.env``.

Precedence (highest first): real environment variables, the ``.env`` file,
then the defaults below. Only the standard library is used so the server
can run on a bare Compute Engine VM.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# The central server: the Compute Engine VM's static external IP address (or a
# DNS name pointing at it). Every client connects here by default, so users
# never need to know or type the address. FS_SERVER_HOST overrides it, e.g.
# "127.0.0.1" to reach the server from a shell on the VM itself.
CENTRAL_SERVER_HOST = "34.59.142.228"  # cnt3004-cloud-file-sharing VM, us-central1-c


class ConfigError(ValueError):
    """Raised when a configuration value is missing or invalid."""


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse simple ``KEY=VALUE`` lines; ignores blanks and ``#`` comments."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ConfigError(f"{path}:{lineno}: expected KEY=VALUE")
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] in "\"'" and value[0] in value[1:]:
            value = value[1 : value.index(value[0], 1)]  # quoted: keep '#' literally
        else:
            # Drop an inline comment. A value that starts with '#' is all comment, e.g.
            # "FS_REGISTRATION_CODE=   # optional" means an empty value.
            value = "" if value.startswith("#") else value.split(" #", 1)[0].split("\t#", 1)[0].strip()
        values[key.strip()] = value
    return values


@dataclass(frozen=True)
class Config:
    host: str = "0.0.0.0"
    port: int = 5050
    storage_dir: Path = PROJECT_ROOT / "storage"
    users_file: Path = PROJECT_ROOT / "users.json"
    metrics_dir: Path = PROJECT_ROOT / "results" / "raw"
    max_clients: int = 32
    chunk_size: int = 64 * 1024
    max_file_size: int = 1024 * 1024 * 1024
    socket_timeout: float = 60.0
    log_level: str = "INFO"
    server_host: str = CENTRAL_SERVER_HOST  # where clients connect (not used by the server)
    allow_registration: bool = True  # may clients create their own accounts?
    registration_code: str = ""  # if set, new accounts must supply this invite code

    def validate(self) -> Config:
        if not 0 <= self.port <= 65535:  # 0 = OS-assigned (tests)
            raise ConfigError(f"FS_PORT must be 0-65535, got {self.port}")
        if self.max_clients < 1:
            raise ConfigError("FS_MAX_CLIENTS must be at least 1")
        if not 1024 <= self.chunk_size <= 16 * 1024 * 1024:
            raise ConfigError("FS_CHUNK_SIZE must be between 1 KiB and 16 MiB")
        if self.max_file_size < 1:
            raise ConfigError("FS_MAX_FILE_SIZE must be positive")
        if self.socket_timeout <= 0:
            raise ConfigError("FS_SOCKET_TIMEOUT must be positive")
        if self.log_level.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ConfigError(f"FS_LOG_LEVEL invalid: {self.log_level}")
        return self


def _resolve_path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def _as_int(source: dict[str, str], key: str, default: int) -> int:
    try:
        return int(source[key]) if key in source else default
    except ValueError as exc:
        raise ConfigError(f"{key} must be an integer") from exc


def _as_bool(source: dict[str, str], key: str, default: bool) -> bool:
    if key not in source:
        return default
    value = source[key].strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{key} must be true or false")


def _as_float(source: dict[str, str], key: str, default: float) -> float:
    try:
        return float(source[key]) if key in source else default
    except ValueError as exc:
        raise ConfigError(f"{key} must be a number") from exc


def load_config(env_file: Path | None = None, environ: dict[str, str] | None = None) -> Config:
    """Build a validated :class:`Config`."""
    source = parse_env_file(env_file if env_file is not None else PROJECT_ROOT / ".env")
    source.update(os.environ if environ is None else environ)
    d = Config()
    return Config(
        host=source.get("FS_HOST", d.host),
        port=_as_int(source, "FS_PORT", d.port),
        storage_dir=_resolve_path(source["FS_STORAGE_DIR"]) if "FS_STORAGE_DIR" in source else d.storage_dir,
        users_file=_resolve_path(source["FS_USERS_FILE"]) if "FS_USERS_FILE" in source else d.users_file,
        metrics_dir=_resolve_path(source["FS_METRICS_DIR"]) if "FS_METRICS_DIR" in source else d.metrics_dir,
        max_clients=_as_int(source, "FS_MAX_CLIENTS", d.max_clients),
        chunk_size=_as_int(source, "FS_CHUNK_SIZE", d.chunk_size),
        max_file_size=_as_int(source, "FS_MAX_FILE_SIZE", d.max_file_size),
        socket_timeout=_as_float(source, "FS_SOCKET_TIMEOUT", d.socket_timeout),
        log_level=source.get("FS_LOG_LEVEL", d.log_level).upper(),
        server_host=source.get("FS_SERVER_HOST", CENTRAL_SERVER_HOST).strip(),
        allow_registration=_as_bool(source, "FS_ALLOW_REGISTRATION", d.allow_registration),
        registration_code=source.get("FS_REGISTRATION_CODE", d.registration_code),
    ).validate()
