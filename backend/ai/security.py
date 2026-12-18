from __future__ import annotations

import ipaddress
import re
import socket
from typing import Iterable, Optional
from urllib.parse import urlparse

from ..database import redact_secrets
from .base import AIErrorCategory, AIProviderError

_FORBIDDEN_HEADER_NAMES = {
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "keep-alive",
    "upgrade",
    "te",
    "trailer",
    "proxy-authenticate",
    "proxy-authorization",
    "cookie",
    "set-cookie",
}

_METADATA_HOSTNAMES = {
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "169.254.169.254",
    "100.100.100.200",
    "fd00:ec2::254",
}

_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9\-_]{1,80}$")


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, allow_local: bool) -> Optional[str]:
    if ip_obj.is_multicast:
        return "Multicast addresses are not permitted for AI endpoints."
    if ip_obj.is_unspecified:
        return "Unspecified IP addresses (0.0.0.0 / ::) are not permitted."
    if ip_obj.is_link_local:
        return "Link-local / cloud metadata addresses (169.254.x.x / fe80::) are strictly blocked."
    if str(ip_obj) in _METADATA_HOSTNAMES:
        return "Cloud metadata IP addresses are strictly blocked."

    if not allow_local:
        if ip_obj.is_loopback or ip_obj.is_private or ip_obj.is_reserved:
            return (
                "Loopback or private network endpoints are blocked by default. "
                "Enable 'Allow local / private endpoints' in Custom API Settings if connecting to an intentional local gateway."
            )
    return None


def validate_custom_endpoint_url(
    url: str,
    *,
    allow_local_endpoints: bool = False,
    resolve_dns: bool = True,
) -> str:
    """
    Validate user-supplied Custom API URL against SSRF, unsafe schemes,
    embedded credentials, and cloud metadata endpoints.
    """
    cleaned = (url or "").strip()
    if not cleaned:
        raise AIProviderError(
            category=AIErrorCategory.INVALID_ENDPOINT,
            user_message="Custom API Base URL is empty.",
        )

    if any(ord(ch) < 32 or ch.isspace() for ch in cleaned):
        raise AIProviderError(
            category=AIErrorCategory.INVALID_ENDPOINT,
            user_message="Custom API Base URL contains invalid whitespace or control characters.",
        )

    try:
        parsed = urlparse(cleaned)
    except Exception as exc:
        raise AIProviderError(
            category=AIErrorCategory.INVALID_ENDPOINT,
            user_message="Custom API Base URL could not be parsed.",
            technical_detail=str(exc),
        ) from exc

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise AIProviderError(
            category=AIErrorCategory.INVALID_ENDPOINT,
            user_message="Custom API Base URL must use http:// or https://.",
        )

    if parsed.username or parsed.password:
        raise AIProviderError(
            category=AIErrorCategory.INVALID_ENDPOINT,
            user_message="Embedded URL credentials (user:pass@host) are not allowed. Store credentials in Credential Manager.",
        )

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise AIProviderError(
            category=AIErrorCategory.INVALID_ENDPOINT,
            user_message="Custom API Base URL is missing a valid hostname.",
        )

    if hostname in _METADATA_HOSTNAMES or hostname.endswith(".internal"):
        raise AIProviderError(
            category=AIErrorCategory.INVALID_ENDPOINT,
            user_message="Internal metadata hostnames are not permitted as Custom API endpoints.",
        )

    # Direct IP literal check
    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        reason = _is_forbidden_ip(ip_obj, allow_local_endpoints)
        if reason:
            raise AIProviderError(
                category=AIErrorCategory.INVALID_ENDPOINT,
                user_message=reason,
            )
    else:
        if not allow_local_endpoints and (hostname == "localhost" or hostname.endswith(".localhost") or hostname.endswith(".local")):
            raise AIProviderError(
                category=AIErrorCategory.INVALID_ENDPOINT,
                user_message=(
                    "Localhost endpoints are blocked by default. "
                    "Enable 'Allow local / private endpoints' in Custom API Settings if connecting to an intentional local gateway."
                ),
            )
        # Resolve hostname when possible to block DNS pointing at metadata or private IPs
        if resolve_dns:
            try:
                port = parsed.port or (443 if scheme == "https" else 80)
                infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
                for info in infos:
                    addr_str = info[4][0]
                    if "%" in addr_str:
                        addr_str = addr_str.split("%", 1)[0]
                    resolved_ip = ipaddress.ip_address(addr_str)
                    reason = _is_forbidden_ip(resolved_ip, allow_local_endpoints)
                    if reason:
                        raise AIProviderError(
                            category=AIErrorCategory.INVALID_ENDPOINT,
                            user_message=reason,
                        )
            except socket.gaierror:
                # Allow network layer to raise clean NETWORK_ERROR during actual request
                pass

    return cleaned


def validate_custom_header_name(header_name: str) -> str:
    cleaned = (header_name or "").strip()
    if not cleaned or not _HEADER_NAME_RE.match(cleaned):
        raise AIProviderError(
            category=AIErrorCategory.INVALID_ENDPOINT,
            user_message="Custom authentication header name contains invalid characters.",
        )
    if cleaned.lower() in _FORBIDDEN_HEADER_NAMES or cleaned.lower().startswith("proxy-"):
        raise AIProviderError(
            category=AIErrorCategory.INVALID_ENDPOINT,
            user_message=f"Header '{cleaned}' is reserved and cannot be used for custom authentication.",
        )
    return cleaned


def scrub_exception_text(value: object, extra_secrets: Iterable[str] = ()) -> str:
    text = str(value or "")
    for secret in extra_secrets:
        s = (secret or "").strip()
        if s and len(s) >= 4:
            text = text.replace(s, "[REDACTED_CREDENTIAL]")
    return redact_secrets(text) or ""
