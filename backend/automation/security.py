from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import urlparse

PROTECTED_PROCESS_NAMES: frozenset[str] = frozenset(
    {
        "system",
        "idle",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "services.exe",
        "lsass.exe",
        "winlogon.exe",
        "explorer.exe",
        "svchost.exe",
        "dwm.exe",
        "spoolsv.exe",
        "taskhostw.exe",
        "runtimebroker.exe",
        "searchui.exe",
        "shellexperiencehost.exe",
        "securityhealthservice.exe",
        "python",
        "python.exe",
        "node",
        "node.exe",
    }
)


def is_protected_process(name: str) -> bool:
    if not name:
        return True
    cleaned = name.strip().lower()
    if cleaned in PROTECTED_PROCESS_NAMES:
        return True
    if any(cleaned.endswith(p) for p in ("system", "lsass.exe", "services.exe", "smss.exe", "csrss.exe")):
        return True
    return False


ALLOWLISTED_MS_SETTINGS_URIS: frozenset[str] = frozenset(
    {
        "ms-settings:",
        "ms-settings:display",
        "ms-settings:sound",
        "ms-settings:notifications",
        "ms-settings:powersleep",
        "ms-settings:network-wifi",
        "ms-settings:network-vpn",
        "ms-settings:bluetooth",
        "ms-settings:easeofaccess",
        "ms-settings:privacy",
        "ms-settings:windowsupdate",
        "ms-settings:about",
    }
)

ALLOWLISTED_SYSTEM_UTILITIES: frozenset[str] = frozenset(
    {
        "notepad",
        "calc",
        "mspaint",
        "cmd",
        "powershell",
        "taskmgr",
        "control",
        "explorer",
        "snippingtool",
    }
)


class AutomationSecurityError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_safe_path(
    raw_path: str,
    *,
    allowed_roots: Optional[list[str]] = None,
    extra_protected_dirs: Optional[list[Path]] = None,
) -> Path:
    if not raw_path or not raw_path.strip():
        raise AutomationSecurityError("invalid_path", "File path cannot be empty.")
    expanded = os.path.expandvars(os.path.expanduser(raw_path.strip()))
    try:
        resolved = Path(expanded).resolve(strict=False)
    except Exception as exc:
        raise AutomationSecurityError("invalid_path", f"Invalid file path: {exc}") from exc

    resolved_str = str(resolved).lower()
    protected_system_dirs = [
        Path("C:/Windows").resolve(),
        Path("C:/Program Files").resolve(),
        Path("C:/Program Files (x86)").resolve(),
        Path("/etc").resolve(),
        Path("/bin").resolve(),
        Path("/sbin").resolve(),
        Path("/usr").resolve(),
        Path("/var").resolve(),
    ]
    for pdir in protected_system_dirs:
        try:
            if resolved.is_relative_to(pdir) and not any(
                resolved.is_relative_to(Path(r).resolve()) for r in (allowed_roots or [])
            ):
                raise AutomationSecurityError(
                    "protected_os_path",
                    f"Access to protected system directory '{pdir}' is blocked.",
                )
        except ValueError:
            pass

    if extra_protected_dirs:
        for pdir in extra_protected_dirs:
            try:
                if resolved.is_relative_to(pdir.resolve()):
                    raise AutomationSecurityError(
                        "protected_path",
                        "Access to application core database or storage directory is blocked.",
                    )
            except ValueError:
                pass

    if allowed_roots and len(allowed_roots) > 0:
        in_allowed = False
        for root in allowed_roots:
            if not root or not root.strip():
                continue
            try:
                root_path = Path(root).resolve()
                if resolved.is_relative_to(root_path):
                    in_allowed = True
                    break
            except Exception:
                pass
        if not in_allowed:
            raise AutomationSecurityError(
                "outside_allowed_roots",
                f"Path '{resolved}' is outside allowed file roots.",
            )

    return resolved


def validate_browser_url(url: str, *, allow_local: bool = False, resolve_dns: bool = True) -> str:
    if not url or not url.strip():
        raise AutomationSecurityError("invalid_url", "URL cannot be empty.")
    cleaned = url.strip()
    if not cleaned.lower().startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise AutomationSecurityError(
            "disallowed_url_scheme",
            f"Unsupported URL scheme '{parsed.scheme}'. Only http:// and https:// are allowed.",
        )

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise AutomationSecurityError("invalid_url", "URL hostname is missing or invalid.")

    is_localhost = hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0")
    if is_localhost and not allow_local:
        raise AutomationSecurityError(
            "local_url_blocked",
            "Localhost/loopback browser navigation requires 'Allow Localhost' enabled in Automation Settings.",
        )

    if hostname == "169.254.169.254" or hostname.endswith(".internal"):
        raise AutomationSecurityError(
            "ssrf_blocked",
            "Access to metadata or internal network services is blocked for security.",
        )

    return cleaned


def sanitize_ms_settings_uri(uri: str) -> str:
    if not uri or not uri.strip():
        return "ms-settings:"
    cleaned = uri.strip().lower()
    if not cleaned.startswith("ms-settings:"):
        cleaned = f"ms-settings:{cleaned}"
    if cleaned not in ALLOWLISTED_MS_SETTINGS_URIS:
        raise AutomationSecurityError(
            "disallowed_settings_uri",
            f"Windows Settings URI '{uri}' is not on the safety allowlist.",
        )
    return cleaned


def wrap_untrusted_content(label: str, content: str, max_chars: int = 3000) -> str:
    safe_text = (content or "")[:max_chars]
    return f"--- START UNTRUSTED {label.upper()} ---\n{safe_text}\n--- END UNTRUSTED {label.upper()} ---"


def contains_disallowed_raw_shell(text: str) -> bool:
    if not text:
        return False
    lower = text.lower()
    forbidden_tokens = ("Invoke-Expression", "iex", "Invoke-Command", "cmd.exe /c", "powershell -enc", "rm -rf /")
    return any(tok.lower() in lower for tok in forbidden_tokens)


def is_sensitive_browser_action(url: str, selector: str) -> bool:
    target_str = f"{url} {selector}".lower()
    sensitive_keywords = (
        "checkout",
        "payment",
        "credit-card",
        "card_number",
        "password",
        "bank",
        "transfer",
        "pay",
        "login",
        "signin",
        "auth",
        "captcha",
    )
    return any(kw in target_str for kw in sensitive_keywords)
