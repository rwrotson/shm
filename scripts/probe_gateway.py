"""Read-only local probe for the existing Zigbee gateway.

Usage: python3 scripts/probe_gateway.py 192.168.1.50
The script does not authenticate, pair devices, or change gateway settings.
"""

import argparse
import socket
import urllib.error
import urllib.request

PORTS = (80, 443, 8080, 1883, 6638, 6668)
HTTPS_PORT = 443


def main() -> None:
    """Probe the gateway's common ports and print what answers."""
    parser = argparse.ArgumentParser()
    parser.add_argument("host", help="gateway IP address or DNS name")
    args = parser.parse_args()
    for port in PORTS:
        try:
            with socket.create_connection((args.host, port), timeout=1):
                print(f"TCP {port}: open")
        except OSError:
            print(f"TCP {port}: closed or filtered")
            continue
        if port not in (80, HTTPS_PORT, 8080):
            continue
        scheme = "https" if port == HTTPS_PORT else "http"
        url = f"{scheme}://{args.host}:{port}/"
        request = urllib.request.Request(  # noqa: S310 - http(s) only
            url,
            headers={"User-Agent": "shm-readonly-probe/1"},
        )
        try:
            with urllib.request.urlopen(request, timeout=3) as response:  # noqa: S310
                preview = response.read(256).decode("utf-8", errors="replace").replace("\n", " ")
                server = response.headers.get("Server", "?")
                print(f"  GET /: {response.status}, Server={server}, body={preview!r}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"  GET /: {exc}")


if __name__ == "__main__":
    main()
