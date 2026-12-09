#!/usr/bin/env python3
"""
geo_guard.py - Optional Fail-Closed Geo-Location & VPN Pre-Flight Guard

When enabled (via Settings UI / app_config.json or GEO_GUARD_ENABLED=true),
verifies that the outbound IPv4 address is not in a blocked country list (default: IR)
before outbound cloud API calls. Uses per-connection IPv4 sockets (thread-safe,
no global socket.getaddrinfo monkey-patching).
"""

import datetime
import http.client
import json
import os
import socket
import ssl
import sys
import threading
import time
import urllib.parse
from typing import List, Optional

import config_loader

# Ensure UTF-8 output on Windows
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


class IranianIPBlockedException(PermissionError):
    """Raised when a blocked country IP address (e.g., Iran) is detected."""
    pass


class GeoCheckFailedException(ConnectionError):
    """Raised when geo-verification endpoints cannot be reached."""
    pass


# Global in-memory cache (60 seconds TTL) guarded by lock
_GEO_LOCK = threading.Lock()
_GEO_CACHE: Optional[dict] = None
_GEO_CACHE_TIME: float = 0.0
_GEO_CACHE_TTL_SEC: float = 60.0

# Optional mock response for automated testing
_MOCK_GEO_DATA: Optional[dict] = None


def set_mock_geo_data(mock_dict: Optional[dict], clear_cache: bool = True) -> None:
    """Sets or clears mock geo-data for unit testing."""
    global _MOCK_GEO_DATA, _GEO_CACHE, _GEO_CACHE_TIME
    with _GEO_LOCK:
        _MOCK_GEO_DATA = mock_dict
        if clear_cache:
            _GEO_CACHE = None
            _GEO_CACHE_TIME = 0.0


def clear_geo_cache() -> None:
    """Clears the in-memory geo-location cache."""
    global _GEO_CACHE, _GEO_CACHE_TIME
    with _GEO_LOCK:
        _GEO_CACHE = None
        _GEO_CACHE_TIME = 0.0


def is_geo_guard_enabled() -> bool:
    """Returns whether outbound Geo-Guard enforcement is currently enabled."""
    cfg = config_loader.load_app_config()
    return bool(cfg.get("geo_guard_enabled", False))


def get_blocked_countries() -> List[str]:
    """Returns uppercase ISO country codes blocked when Geo-Guard is enabled."""
    cfg = config_loader.load_app_config()
    raw = cfg.get("geo_guard_blocked_countries", ["IR"])
    if isinstance(raw, str):
        raw = [c.strip() for c in raw.split(",")]
    if not isinstance(raw, list):
        return ["IR"]
    codes = [str(c).strip().upper() for c in raw if str(c).strip()]
    return codes or ["IR"]


def _create_ipv4_connection(address, timeout=2.5):
    """Thread-safe IPv4-only TCP socket connection (never mutates global socket state)."""
    host, port = address
    last_err = None
    infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    for af, socktype, proto, _canon, sa in infos:
        sock = None
        try:
            sock = socket.socket(af, socktype, proto)
            sock.settimeout(timeout)
            sock.connect(sa)
            return sock
        except OSError as err:
            last_err = err
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
    if last_err is not None:
        raise last_err
    raise OSError(f"No IPv4 address found for {host}")


class _IPv4HTTPConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = _create_ipv4_connection((self.host, self.port), self.timeout)


class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        raw_sock = _create_ipv4_connection((self.host, self.port), self.timeout)
        ctx = self._context if hasattr(self, "_context") else ssl.create_default_context()
        self.sock = ctx.wrap_socket(raw_sock, server_hostname=self.host)


def _force_ipv4_http_get(url: str, timeout_sec: float = 2.5) -> str:
    """Performs a thread-safe IPv4-only HTTP(S) GET request."""
    parsed = urllib.parse.urlparse(url)
    is_https = parsed.scheme.lower() == "https"
    host = parsed.hostname
    if not host:
        raise ValueError(f"Invalid URL: {url}")
    port = parsed.port or (443 if is_https else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    conn = (
        _IPv4HTTPSConnection(host, port, timeout=timeout_sec, context=ssl.create_default_context())
        if is_https
        else _IPv4HTTPConnection(host, port, timeout=timeout_sec)
    )
    try:
        conn.request("GET", path, headers={"User-Agent": "Uni-Transcript/2.0", "Connection": "close"})
        resp = conn.getresponse()
        if resp.status >= 400:
            raise GeoCheckFailedException(f"HTTP {resp.status} from {host}")
        return resp.read().decode("utf-8", errors="replace")
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _query_canary_endpoint(url: str, parse_mode: str, timeout: float = 2.5) -> Optional[dict]:
    """Queries a single geo-canary endpoint with timeout."""
    try:
        raw = _force_ipv4_http_get(url, timeout_sec=timeout)
        if parse_mode == "json":
            data = json.loads(raw)
            country = data.get("country") or data.get("country_code")
            ip = data.get("ip") or data.get("query", "0.0.0.0")
            if country:
                return {"country": str(country).strip().upper(), "ip": str(ip).strip()}
        elif parse_mode == "trace":
            parsed = {}
            for line in raw.strip().splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    parsed[k.strip()] = v.strip()
            country = parsed.get("loc")
            ip = parsed.get("ip", "0.0.0.0")
            if country:
                return {"country": str(country).strip().upper(), "ip": str(ip).strip()}
    except Exception:
        return None
    return None


def verify_outbound_ip(force_refresh: bool = False, force_check: bool = False) -> dict:
    """
    Verifies that the outbound public IP is not located in a blocked country when enabled.

    When Geo-Guard is disabled (and no test mock is active and `force_check` is False),
    returns immediately without making external network calls:
        {"status": "disabled", "enabled": False, "country": "N/A", "ip": "", "timestamp": "..."}
    """
    global _GEO_CACHE, _GEO_CACHE_TIME

    with _GEO_LOCK:
        mock_data = _MOCK_GEO_DATA

    # Mock path (used by automated tests) always evaluates regardless of toggle
    if mock_data is not None:
        now = time.time()
        with _GEO_LOCK:
            if not force_refresh and _GEO_CACHE is not None and (now - _GEO_CACHE_TIME < _GEO_CACHE_TTL_SEC):
                return _GEO_CACHE
        country = str(mock_data.get("country", "")).upper()
        blocked = get_blocked_countries()
        if country in blocked:
            raise IranianIPBlockedException(
                f"Blocked region IP detected ({country} - Mock). Outbound cloud API calls are blocked."
            )
        result = {
            "status": "ok",
            "enabled": True,
            "country": country,
            "ip": mock_data.get("ip", "127.0.0.1"),
            "source": "mock",
            "timestamp": datetime.datetime.now().isoformat(),
        }
        with _GEO_LOCK:
            _GEO_CACHE = result
            _GEO_CACHE_TIME = now
        return result

    if not force_check and not is_geo_guard_enabled():
        return {
            "status": "disabled",
            "enabled": False,
            "country": "N/A",
            "ip": "",
            "timestamp": datetime.datetime.now().isoformat(),
        }

    now = time.time()
    with _GEO_LOCK:
        if not force_refresh and _GEO_CACHE is not None and (now - _GEO_CACHE_TIME < _GEO_CACHE_TTL_SEC):
            return _GEO_CACHE

    endpoints = [
        ("https://api.country.is", "json"),
        ("https://ipinfo.io/json", "json"),
        ("https://cloudflare.com/cdn-cgi/trace", "trace"),
    ]

    detected = None
    for url, mode in endpoints:
        res = _query_canary_endpoint(url, mode, timeout=2.5)
        if res and res.get("country"):
            detected = res
            break

    if not detected:
        raise GeoCheckFailedException(
            "Geo-Guard Failure: Could not verify outbound IP location across canary endpoints. "
            "Check internet/VPN connectivity or disable Geo-Guard in Settings."
        )

    country_code = detected["country"]
    ip_addr = detected["ip"]
    blocked = get_blocked_countries()

    if country_code in blocked:
        raise IranianIPBlockedException(
            f"Blocked region IP detected ({ip_addr} - {country_code}). "
            f"Outbound cloud API calls are blocked by Geo-Guard. Connect your VPN and retry."
        )

    result = {
        "status": "ok",
        "enabled": True,
        "country": country_code,
        "ip": ip_addr,
        "timestamp": datetime.datetime.now().isoformat(),
    }

    with _GEO_LOCK:
        _GEO_CACHE = result
        _GEO_CACHE_TIME = now
    return result


if __name__ == "__main__":
    try:
        print("Checking Geo-Guard network canary...")
        info = verify_outbound_ip(force_refresh=True, force_check=True)
        print(f"SUCCESS: Country={info['country']} | IP={info['ip']} (Allowed)")
    except IranianIPBlockedException as e:
        print(f"HARD BLOCKED: {e}", file=sys.stderr)
        sys.exit(2)
    except GeoCheckFailedException as e:
        print(f"CHECK FAILED: {e}", file=sys.stderr)
        sys.exit(1)
