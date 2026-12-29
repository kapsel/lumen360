"""Find out which address the scanner answers on.

The scanner has a fixed address per interface: one on its own Wi-Fi network and one on Ethernet.
All candidates are probed at once; when several answer, the first in ``PREFERENCE`` wins.
"""
from __future__ import annotations

import shutil
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

AUTO = "auto"
DEFAULT_CANDIDATES = {"192.168.20.90": "Ethernet", "192.168.10.90": "Wi-Fi"}
PREFERENCE = ["Ethernet", "Wi-Fi"]       # the wired link is faster for downloads


@dataclass(frozen=True)
class Found:
    host: str
    link: str            # "Ethernet", "Wi-Fi", or "" for a manually entered address


def _socket_probe(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _curl_probe(host: str, port: int, timeout: float) -> bool:
    # A Python started from a macOS terminal can be denied the local network while curl is not.
    curl = shutil.which("curl")
    if not curl:
        return False
    try:
        done = subprocess.run(
            [curl, "-s", "-o", "/dev/null", "--connect-timeout", str(timeout),
             "--max-time", str(timeout + 3), "-l", f"ftp://anonymous:@{host}:{port}/"],
            capture_output=True, timeout=timeout + 5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def reachable(host: str, port: int = 21, timeout: float = 2.0) -> bool:
    return _socket_probe(host, port, timeout) or _curl_probe(host, port, timeout)


def find_scanner(candidates: dict[str, str] | None = None, port: int = 21,
                 timeout: float = 2.0) -> Found | None:
    """Probe every candidate address in parallel and return the preferred one that answers."""
    candidates = DEFAULT_CANDIDATES if candidates is None else candidates
    if not candidates:
        return None
    hosts = list(candidates)
    with ThreadPoolExecutor(max_workers=len(hosts)) as pool:
        alive = [h for h, up in zip(hosts, pool.map(lambda h: reachable(h, port, timeout), hosts))
                 if up]
    if not alive:
        return None

    def rank(host: str) -> int:
        link = candidates[host]
        return PREFERENCE.index(link) if link in PREFERENCE else len(PREFERENCE)

    best = min(alive, key=lambda h: (rank(h), hosts.index(h)))
    return Found(best, candidates[best])


def resolve(host: str, candidates: dict[str, str] | None = None, port: int = 21,
            timeout: float = 2.0) -> Found | None:
    """``host`` is an address or ``"auto"``.  A fixed address is returned without probing."""
    if host and host != AUTO:
        known = DEFAULT_CANDIDATES if candidates is None else candidates
        return Found(host, known.get(host, ""))
    return find_scanner(candidates, port, timeout)
