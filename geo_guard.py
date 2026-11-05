#!/usr/bin/env python3
"""
geo_guard.py - Fail-Closed Iran Geo-Location & VPN Pre-Flight Guard

Enforces strict network geo-checks before any outbound Google Gemini API call.
Blocks execution if an Iranian IP is detected or if geo-verification fails.
Forces IPv4 resolution to prevent silent un-tunneled IPv6 leakage.
"""

import datetime
import json
import socket
import sys
import time
import urllib.request
from typing import Optional

# Ensure UTF-8 output on Windows
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


class IranianIPBlockedException(PermissionError):
    """Raised when an Iranian IP address is detected."""
    pass


class GeoCheckFailedException(ConnectionError):
    """Raised when geo-verification endpoints cannot be reached."""
    pass


# Global in-memory cache (60 seconds TTL)
_GEO_CACHE: Optional[dict] = None
_GEO_CACHE_TIME: float = 0.0
_GEO_CACHE_TTL_SEC: float = 60.0

# Optional mock response for automated testing
_MOCK_GEO_DATA: Optional[dict] = None


def set_mock_geo_data(mock_dict: Optional[dict], clear_cache: bool = True) -> None:
    """Sets or clears mock geo-data for unit testing."""
    global _MOCK_GEO_DATA, _GEO_CACHE
    _MOCK_GEO_DATA = mock_dict
    if clear_cache:
        _GEO_CACHE = None


def clear_geo_cache() -> None:
    """Clears the in-memory geo-location cache."""
    global _GEO_CACHE, _GEO_CACHE_TIME
    _GEO_CACHE = None
    _GEO_CACHE_TIME = 0.0


def _force_ipv4_http_get(url: str, timeout_sec: float = 2.5) -> str:
    """
    Performs an HTTP GET request forcing IPv4 to eliminate IPv6 leaks.
    """
    # Create request with browser User-Agent
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "curl/8.4.0 (Windows NT 10.0; x64)"}
    )
    
    # Custom opener forcing IPv4 via socket.AF_INET
    orig_getaddrinfo = socket.getaddrinfo

    def ipv4_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        return orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)

    socket.getaddrinfo = ipv4_getaddrinfo
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as response:
            return response.read().decode("utf-8", errors="replace")
    finally:
        socket.getaddrinfo = orig_getaddrinfo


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
            # Cloudflare cdn-cgi/trace key=value format
            lines = raw.strip().splitlines()
            parsed = {}
            for line in lines:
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


def verify_outbound_ip(force_refresh: bool = False) -> dict:
    """
    Verifies that the outbound public IP is not located in Iran.
    
    Returns:
        dict: {"status": "ok", "country": "DE", "ip": "1.2.3.4", "timestamp": "..."}
        
    Raises:
        IranianIPBlockedException: If IP country is "IR".
        GeoCheckFailedException: If geo-location cannot be determined.
    """
    global _GEO_CACHE, _GEO_CACHE_TIME

    now = time.time()
    if not force_refresh and _GEO_CACHE is not None and (now - _GEO_CACHE_TIME < _GEO_CACHE_TTL_SEC):
        return _GEO_CACHE

    # Check mock override (for unit testing)
    if _MOCK_GEO_DATA is not None:
        country = _MOCK_GEO_DATA.get("country", "").upper()
        if country == "IR":
            raise IranianIPBlockedException(
                "🚫 Iranian IP detected (Mock). Outbound Google API calls are strictly blocked."
            )
        result = {
            "status": "ok",
            "country": country,
            "ip": _MOCK_GEO_DATA.get("ip", "127.0.0.1"),
            "source": "mock",
            "timestamp": datetime.datetime.now().isoformat()
        }
        _GEO_CACHE = result
        _GEO_CACHE_TIME = now
        return result

    # Multi-endpoint Canary Quorum
    endpoints = [
        ("https://api.country.is", "json"),
        ("https://ipinfo.io/json", "json"),
        ("https://cloudflare.com/cdn-cgi/trace", "trace"),
    ]

    last_error = None
    detected = None

    for url, mode in endpoints:
        res = _query_canary_endpoint(url, mode, timeout=2.5)
        if res and res.get("country"):
            detected = res
            break

    if not detected:
        raise GeoCheckFailedException(
            "🚫 Geo-Guard Failure: Could not verify outbound IP location across canary endpoints. "
            "Please check internet/VPN connectivity before contacting Google APIs."
        )

    country_code = detected["country"]
    ip_addr = detected["ip"]

    # FAIL-CLOSED: Strict Iran IP Block
    if country_code == "IR":
        raise IranianIPBlockedException(
            f"🚫 Iranian IP detected ({ip_addr} - IR). "
            f"Google Gemini API calls are strictly blocked to prevent geo-fencing errors. "
            f"Please connect your VPN and retry."
        )

    result = {
        "status": "ok",
        "country": country_code,
        "ip": ip_addr,
        "timestamp": datetime.datetime.now().isoformat()
    }

    _GEO_CACHE = result
    _GEO_CACHE_TIME = now
    return result


if __name__ == "__main__":
    try:
        print("Checking Geo-Guard network canary...")
        info = verify_outbound_ip(force_refresh=True)
        print(f"SUCCESS: Country={info['country']} | IP={info['ip']} (Allowed)")
    except IranianIPBlockedException as e:
        print(f"HARD BLOCKED: {e}", file=sys.stderr)
        sys.exit(2)
    except GeoCheckFailedException as e:
        print(f"CHECK FAILED: {e}", file=sys.stderr)
        sys.exit(1)

