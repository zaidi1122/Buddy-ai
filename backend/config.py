from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse


def normalize_origin(raw_url: str) -> str:
    """Return normalized 'scheme://netloc' origin string or empty string."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    return ""


def default_data_dir() -> Path:
    """Resolve an appropriate local application data directory."""
    env_dir = os.environ.get("BUDDY_DATA_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()

    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return (Path(local_app_data) / "BuddyAI").resolve()

    return (Path(__file__).resolve().parent / "data").resolve()


@dataclass(frozen=True)
class BackendConfig:
    host: str = field(default_factory=lambda: os.environ.get("BUDDY_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.environ.get("BUDDY_PORT", "8001")))
    data_dir: Path = field(default_factory=default_data_dir)
    db_path: Path = field(init=False)
    vault_path: Path = field(init=False)
    vault_key_path: Path = field(init=False)
    keyring_service: str = field(
        default_factory=lambda: os.environ.get("BUDDY_KEYRING_SERVICE", "BuddyAI.DesktopAssistant")
    )
    allow_vault_fallback: bool = field(
        default_factory=lambda: os.environ.get("BUDDY_ALLOW_VAULT_FALLBACK", "true").lower()
        in ("1", "true", "yes")
    )
    allowed_origins: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        resolved_data = self.data_dir.resolve()
        object.__setattr__(self, "data_dir", resolved_data)

        env_db = os.environ.get("BUDDY_DB_PATH")
        db_target = Path(env_db).expanduser().resolve() if env_db else (resolved_data / "buddy.db")
        object.__setattr__(self, "db_path", db_target)

        env_vault = os.environ.get("BUDDY_VAULT_PATH")
        vault_target = (
            Path(env_vault).expanduser().resolve()
            if env_vault
            else (resolved_data / "credentials.vault.enc")
        )
        object.__setattr__(self, "vault_path", vault_target)

        env_key = os.environ.get("BUDDY_VAULT_KEY_PATH")
        key_target = (
            Path(env_key).expanduser().resolve()
            if env_key
            else (resolved_data / "credentials.vault.key")
        )
        object.__setattr__(self, "vault_key_path", key_target)

        if not self.allowed_origins:
            raw_origins = os.environ.get(
                "BUDDY_ALLOW_ORIGINS",
                "http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173",
            )
            origins: list[str] = []
            for item in raw_origins.split(","):
                norm = normalize_origin(item) or item.strip()
                if norm and norm not in origins:
                    origins.append(norm)
            app_url_origin = normalize_origin(os.environ.get("APP_URL", ""))
            if app_url_origin and app_url_origin not in origins:
                origins.append(app_url_origin)
            object.__setattr__(self, "allowed_origins", origins)
