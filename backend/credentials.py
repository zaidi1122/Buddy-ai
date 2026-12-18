from __future__ import annotations

import json
import os
import stat
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import keyring
from cryptography.fernet import Fernet, InvalidToken
from keyring.errors import KeyringError, PasswordDeleteError

from .database import DatabaseManager
from .models import CredentialProviderKey, CredentialStatus, CredentialStorageHealth


class CredentialStorageError(RuntimeError):
    """Raised when reading/writing/deleting a secret in secure storage fails."""


def mask_secret(secret: str) -> str:
    """Create a non-reversible masked preview for UI display (never exposes raw key)."""
    trimmed = secret.strip()
    if not trimmed:
        return ""
    if len(trimmed) <= 8:
        return "••••"
    if len(trimmed) < 12:
        return f"••••{trimmed[-3:]}"
    return f"{trimmed[:4]}••••{trimmed[-4:]}"


class _EncryptedLocalVault:
    """
    Authenticated Fernet-encrypted credential vault with 0o600 permissions.
    Used on headless Linux/container environments where Windows Credential Manager
    or desktop SecretService is unavailable.
    """

    def __init__(self, vault_path: Path, key_path: Path) -> None:
        self.vault_path = vault_path
        self.key_path = key_path
        self._lock = threading.RLock()

    def _ensure_dir(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, stat.S_IRWXU)
        except OSError:
            pass

    def _load_or_create_fernet(self) -> Fernet:
        self._ensure_dir(self.key_path)
        if not self.key_path.exists():
            raw_key = Fernet.generate_key()
            fd = os.open(
                str(self.key_path),
                os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                stat.S_IRUSR | stat.S_IWUSR,
            )
            try:
                os.write(fd, raw_key)
            finally:
                os.close(fd)
        else:
            raw_key = self.key_path.read_bytes().strip()
        return Fernet(raw_key)

    def _read_map(self, fernet: Fernet) -> dict[str, str]:
        if not self.vault_path.exists():
            return {}
        encrypted = self.vault_path.read_bytes()
        if not encrypted:
            return {}
        try:
            plaintext = fernet.decrypt(encrypted)
            parsed = json.loads(plaintext.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("Vault payload corrupted.")
            return {str(k): str(v) for k, v in parsed.items()}
        except (InvalidToken, json.JSONDecodeError, ValueError) as exc:
            raise CredentialStorageError(f"Encrypted credential vault could not be decrypted: {exc}") from exc

    def _write_map(self, fernet: Fernet, data: dict[str, str]) -> None:
        self._ensure_dir(self.vault_path)
        token = fernet.encrypt(json.dumps(data, separators=(",", ":")).encode("utf-8"))
        fd = os.open(
            str(self.vault_path),
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
            stat.S_IRUSR | stat.S_IWUSR,
        )
        try:
            os.write(fd, token)
        finally:
            os.close(fd)

    def set_password(self, account: str, secret: str) -> None:
        with self._lock:
            fernet = self._load_or_create_fernet()
            data = self._read_map(fernet)
            data[account] = secret
            self._write_map(fernet, data)

    def get_password(self, account: str) -> Optional[str]:
        with self._lock:
            if not self.vault_path.exists():
                return None
            fernet = self._load_or_create_fernet()
            data = self._read_map(fernet)
            return data.get(account)

    def delete_password(self, account: str) -> None:
        with self._lock:
            if not self.vault_path.exists():
                return
            fernet = self._load_or_create_fernet()
            data = self._read_map(fernet)
            if account in data:
                del data[account]
                self._write_map(fernet, data)

    def verify_accessible(self) -> None:
        with self._lock:
            fernet = self._load_or_create_fernet()
            self._read_map(fernet)


class CredentialManager:
    """
    Manages provider API secrets using Windows Credential Manager (via `keyring`)
    when available, or an encrypted local vault on headless systems.
    """

    def __init__(
        self,
        *,
        db: DatabaseManager,
        service_name: str,
        vault_path: Path,
        key_path: Path,
        allow_vault_fallback: bool = True,
        keyring_backend: Optional[Any] = None,
    ) -> None:
        self.db = db
        self.service_name = service_name
        self.allow_vault_fallback = allow_vault_fallback
        self._vault = _EncryptedLocalVault(vault_path=vault_path, key_path=key_path)
        self._custom_keyring = keyring_backend
        self._backend_name = "Unavailable"
        self._is_os_native = False
        self._use_vault = False
        self._probe_error: Optional[str] = None
        self._probe_backend()

    def _probe_backend(self) -> None:
        try:
            active_kr = self._custom_keyring if self._custom_keyring is not None else keyring.get_keyring()
            kr_module = type(active_kr).__module__
            kr_name = type(active_kr).__name__
            is_dummy = "fail" in kr_module.lower() or "null" in kr_module.lower()

            if not is_dummy:
                self._use_vault = False
                self._is_os_native = True
                if "windows" in kr_module.lower() or "winvault" in kr_name.lower():
                    self._backend_name = "Windows Credential Manager"
                else:
                    self._backend_name = f"OS Keyring ({kr_name})"
                self._probe_error = None
                return

            if self.allow_vault_fallback:
                self._vault.verify_accessible()
                self._use_vault = True
                self._is_os_native = False
                self._backend_name = "Encrypted Local Vault (Fernet)"
                self._probe_error = None
                return

            self._use_vault = False
            self._is_os_native = False
            self._backend_name = "Unavailable"
            self._probe_error = "No OS Credential Manager backend is available on this host."
        except Exception as exc:
            self._use_vault = False
            self._is_os_native = False
            self._backend_name = "Unavailable"
            self._probe_error = str(exc)

    def check_health(self) -> CredentialStorageHealth:
        self._probe_backend()
        return CredentialStorageHealth(
            available=self._probe_error is None,
            backend=self._backend_name,
            is_os_native=self._is_os_native,
            error=self._probe_error,
        )

    def _account_name(self, provider: CredentialProviderKey) -> str:
        return f"provider:{provider.value}:api_key"

    def set_secret(self, provider: CredentialProviderKey, api_key: str) -> CredentialStatus:
        health = self.check_health()
        if not health.available:
            raise CredentialStorageError(health.error or "Credential storage unavailable.")

        cleaned = api_key.strip()
        if not cleaned:
            raise CredentialStorageError("Cannot store an empty credential.")

        account = self._account_name(provider)
        try:
            if self._use_vault:
                self._vault.set_password(account, cleaned)
            elif self._custom_keyring is not None:
                self._custom_keyring.set_password(self.service_name, account, cleaned)
            else:
                keyring.set_password(self.service_name, account, cleaned)
        except (KeyringError, OSError, Exception) as exc:
            raise CredentialStorageError(f"Failed to store credential for {provider.value}: {exc}") from exc

        masked = mask_secret(cleaned)
        self.db.set_credential_metadata(
            provider=provider,
            configured=True,
            masked_preview=masked,
        )
        return CredentialStatus(
            provider=provider,
            configured=True,
            masked_preview=masked,
            backend_name=self._backend_name,
            updated_at=datetime.now(timezone.utc).isoformat(),
        )

    def get_secret_internal(self, provider: CredentialProviderKey) -> Optional[str]:
        """
        Retrieve plaintext credential strictly for internal backend service usage.
        Must NEVER be serialized to HTTP responses, WebSockets, or logs.
        """
        health = self.check_health()
        if not health.available:
            raise CredentialStorageError(health.error or "Credential storage unavailable.")

        account = self._account_name(provider)
        try:
            if self._use_vault:
                return self._vault.get_password(account)
            if self._custom_keyring is not None:
                return self._custom_keyring.get_password(self.service_name, account)
            return keyring.get_password(self.service_name, account)
        except (KeyringError, OSError, Exception) as exc:
            raise CredentialStorageError(f"Failed to retrieve credential for {provider.value}: {exc}") from exc

    def delete_secret(self, provider: CredentialProviderKey) -> CredentialStatus:
        health = self.check_health()
        if not health.available:
            raise CredentialStorageError(health.error or "Credential storage unavailable.")

        account = self._account_name(provider)
        try:
            if self._use_vault:
                self._vault.delete_password(account)
            elif self._custom_keyring is not None:
                try:
                    self._custom_keyring.delete_password(self.service_name, account)
                except PasswordDeleteError:
                    pass
            else:
                try:
                    keyring.delete_password(self.service_name, account)
                except PasswordDeleteError:
                    pass
        except (KeyringError, OSError, Exception) as exc:
            raise CredentialStorageError(f"Failed to delete credential for {provider.value}: {exc}") from exc

        self.db.set_credential_metadata(
            provider=provider,
            configured=False,
            masked_preview=None,
        )
        return CredentialStatus(
            provider=provider,
            configured=False,
            masked_preview=None,
            backend_name=self._backend_name,
            updated_at=datetime.now(timezone.utc).isoformat(),
        )

    def get_status(self, provider: CredentialProviderKey) -> CredentialStatus:
        """
        Return masked status without decrypting/retrieving the secret unless metadata
        is absent and needs one-time reconciliation.
        """
        meta = self.db.get_all_credential_metadata().get(provider.value)
        if meta is not None:
            is_configured = bool(meta.get("configured"))
            if is_configured and self._use_vault and not self._vault.vault_path.exists():
                self.db.set_credential_metadata(
                    provider=provider,
                    configured=False,
                    masked_preview=None,
                )
                return CredentialStatus(
                    provider=provider,
                    configured=False,
                    masked_preview=None,
                    backend_name=self._backend_name,
                    updated_at=meta.get("updated_at"),
                )
            return CredentialStatus(
                provider=provider,
                configured=is_configured,
                masked_preview=meta.get("masked_preview") if is_configured else None,
                backend_name=self._backend_name,
                updated_at=meta.get("updated_at"),
            )

        # Reconcile if OS credential manager already holds a key from a previous install
        secret = self.get_secret_internal(provider)
        if secret:
            masked = mask_secret(secret)
            self.db.set_credential_metadata(provider=provider, configured=True, masked_preview=masked)
            return CredentialStatus(
                provider=provider,
                configured=True,
                masked_preview=masked,
                backend_name=self._backend_name,
                updated_at=datetime.now(timezone.utc).isoformat(),
            )

        return CredentialStatus(
            provider=provider,
            configured=False,
            masked_preview=None,
            backend_name=self._backend_name,
            updated_at=None,
        )

    def list_statuses(self) -> dict[CredentialProviderKey, CredentialStatus]:
        return {provider: self.get_status(provider) for provider in CredentialProviderKey}
