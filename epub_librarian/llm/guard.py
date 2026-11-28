"""Privacy guard: the application only ever talks to a model running on this machine.

* only loopback hosts are accepted (localhost, 127.0.0.0/8, ::1);
* LAN addresses (192.168.x.x, 10.x...) only if the user explicitly enabled ``llm.allow_lan``;
* public addresses and host names are always refused (no DNS resolution is attempted);
* system proxies are bypassed so the request cannot be relayed elsewhere.
"""

from __future__ import annotations

import ipaddress
import json
import socket
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

from epub_librarian.core.errors import LLMUnavailableError, PrivacyError

_LOCAL_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost"}


def classify_host(url: str) -> str:
    """Return "loopback", "lan" or "remote"."""
    host = (urlparse(url).hostname or "").lower()
    if host in _LOCAL_NAMES or host.endswith(".localhost"):
        return "loopback"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "remote"  # a name we would have to resolve: refuse
    if ip.is_loopback:
        return "loopback"
    if ip.is_private or ip.is_link_local:
        return "lan"
    return "remote"


def ensure_local_url(url: str, allow_lan: bool = False) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise PrivacyError(f"URL refusée (schéma non supporté) : {url}")
    kind = classify_host(url)
    if kind == "loopback" or (kind == "lan" and allow_lan):
        return
    if kind == "lan":
        raise PrivacyError(
            f"Le serveur {parsed.hostname} est sur le réseau local : activez « Autoriser le réseau local » "
            "dans les réglages si c'est voulu."
        )
    raise PrivacyError(
        f"Adresse non locale refusée : {parsed.hostname}. EPUB Librarian ne contacte jamais Internet."
    )


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never use a system proxy


def http_json(
    url: str, payload: dict[str, Any] | None = None, timeout: float = 60.0, allow_lan: bool = False
) -> dict[str, Any]:
    ensure_local_url(url, allow_lan)
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST" if data is not None else "GET",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )  # fmt: skip
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500] if e.fp else ""
        raise HTTPStatusError(e.code, detail) from e
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
        raise LLMUnavailableError(f"Serveur LLM injoignable ({url}) : {e}") from e
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise LLMUnavailableError(f"Réponse non JSON du serveur LLM : {e}") from e


class HTTPStatusError(LLMUnavailableError):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail
