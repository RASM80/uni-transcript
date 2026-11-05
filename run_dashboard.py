#!/usr/bin/env python3
"""
run_dashboard.py - Local Server Launcher with Mobile Pairing QR Code

Discovers local network IPv4 address, generates a mobile onboarding QR code,
and launches the FastAPI Uni-Transcript Control Center on 0.0.0.0:8000.
"""

import socket
import sys
import qrcode
from pathlib import Path
from server import get_or_create_pin


def get_local_lan_ip() -> str:
    """Discovers the active Wi-Fi / LAN IPv4 address of the host machine."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # Doesn't actually send traffic; determines routing interface
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    except Exception:
        ip = "127.0.0.1"
    finally:
        s.close()
    return ip


def print_pairing_banner(lan_ip: str, port: int, pin: str):
    url = f"http://{lan_ip}:{port}"
    print("\n" + "=" * 70)
    print("   Uni-Transcript Academic Control Center & Mobile Ingress")
    print("=" * 70)
    print(f"\n[Laptop Local Address] : http://localhost:{port}")
    print(f"[Mobile Wi-Fi Address] : {url}")
    print(f"[Security PIN]         : {pin}")
    print("\nScan this QR code with your mobile phone camera to open:")
    print("-" * 70)

    try:
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    except Exception:
        print(f"  --> Navigate to: {url} on your phone")

    print("-" * 70)
    print("Server is listening on 0.0.0.0:8000. Press Ctrl+C to stop.")
    print("=" * 70 + "\n")


def main():
    lan_ip = get_local_lan_ip()
    port = 8000
    pin = get_or_create_pin()

    print_pairing_banner(lan_ip, port, pin)

    import uvicorn
    uvicorn.run("server:app", host="0.0.0.0", port=port, reload=False, log_level="info")


if __name__ == "__main__":
    main()

