#!/usr/bin/env python3
"""
run_dashboard.py - Local & LAN Server Launcher with Mobile Pairing QR Code

Discovers local network IPv4 address, verifies FFmpeg/FFprobe availability,
supports HOST, PORT, SSL_CERTFILE, and SSL_KEYFILE via environment/.env,
prints a mobile onboarding QR code, and launches the FastAPI Uni-Transcript server.
"""

import os
import socket
import sys
import qrcode

import config_loader
from server import check_ffmpeg_available, ensure_auth_initialized


def get_local_lan_ip() -> str:
    """Discovers the active Wi-Fi / LAN IPv4 address of the host machine."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    except Exception:
        ip = "127.0.0.1"
    finally:
        s.close()
    return ip


def print_pairing_banner(lan_ip: str, port: int, scheme: str, pin_info: dict, ffmpeg_info: dict):
    url = f"{scheme}://{lan_ip}:{port}"
    local_url = f"{scheme}://localhost:{port}"
    print("\n" + "=" * 70)
    print("   Uni-Transcript Academic Control Center & Mobile Ingress")
    print("=" * 70)
    print(f"\n[Local Address]  : {local_url}")
    print(f"[Mobile LAN URL] : {url}")
    print(f"[Data Directory] : {config_loader.DATA_DIR}")
    if pin_info.get("is_default"):
        print("[Security PIN]   : 123456 (default — change it in Settings -> Security)")
    else:
        print("[Security PIN]   : Custom PIN configured (stored hashed in data/.web_auth.json)")
    if not ffmpeg_info.get("ok"):
        print("[WARNING]        : FFmpeg/FFprobe not found on PATH! Audio chunking requires FFmpeg.")
    else:
        print("[FFmpeg Status]  : OK")
    if scheme == "http":
        print("[Mobile Mic Tip] : Browsers require HTTPS for in-browser mic recording over LAN IP.")
        print("                   Set SSL_CERTFILE & SSL_KEYFILE in .env to enable HTTPS.")
    print("\nScan this QR code with your mobile phone camera to open:")
    print("-" * 70)

    try:
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    except Exception:
        print(f"  --> Navigate to: {url} on your phone")

    print("-" * 70)
    print(f"Server is listening on {scheme}://{os.environ.get('HOST', '0.0.0.0')}:{port}. Press Ctrl+C to stop.")
    print("=" * 70 + "\n")


def main():
    host = os.environ.get("HOST", "0.0.0.0").strip() or "0.0.0.0"
    try:
        port = int(os.environ.get("PORT", "8000"))
    except ValueError:
        port = 8000

    ssl_certfile = os.environ.get("SSL_CERTFILE", "").strip() or None
    ssl_keyfile = os.environ.get("SSL_KEYFILE", "").strip() or None
    scheme = "https" if (ssl_certfile and ssl_keyfile) else "http"

    lan_ip = get_local_lan_ip()
    pin_info = ensure_auth_initialized()
    ffmpeg_info = check_ffmpeg_available()

    print_pairing_banner(lan_ip, port, scheme, pin_info, ffmpeg_info)

    import uvicorn
    kwargs = {
        "host": host,
        "port": port,
        "reload": False,
        "log_level": "info",
    }
    if ssl_certfile and ssl_keyfile:
        kwargs["ssl_certfile"] = ssl_certfile
        kwargs["ssl_keyfile"] = ssl_keyfile
    uvicorn.run("server:app", **kwargs)


if __name__ == "__main__":
    main()
