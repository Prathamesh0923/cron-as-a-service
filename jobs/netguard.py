"""SSRF guard: optionally refuse URLs that resolve to private/internal addresses."""
import ipaddress
import socket
from urllib.parse import urlsplit

from django.conf import settings


class BlockedTargetError(ValueError):
    pass


def check_target(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise BlockedTargetError("Only http and https URLs are allowed.")
    if settings.CRON_SERVICE["ALLOW_PRIVATE_TARGETS"]:
        return
    host = parts.hostname
    if not host:
        raise BlockedTargetError("URL has no host.")
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise BlockedTargetError(f"Could not resolve host {host!r}.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise BlockedTargetError(f"Host {host!r} resolves to a non-public address.")
