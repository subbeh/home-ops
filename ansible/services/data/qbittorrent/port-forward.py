#!/usr/bin/env python3
# Keeps the port Proton forwards to the tunnel open (NAT-PMP, a 60 s lease) and qBittorrent
# listening on it. Runs in qBittorrent's container, see services/qbittorrent.yaml. Tested by
# scripts/qbittorrent-port-forward.test.py.
import json
import socket
import struct
import time
import urllib.parse
import urllib.request

GATEWAY = ("10.2.0.1", 5351)
API = "http://127.0.0.1:8080/api/v2/app/"
UDP, TCP = 1, 2


def map_port(protocol, port):
    """Lease `port` for 60 s; returns the port Proton assigned, which can be another one."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(5)
        s.connect(GATEWAY)
        s.send(struct.pack("!BBHHHI", 0, protocol, 0, 0, port, 60))
        _, _, result, _, _, assigned, _ = struct.unpack("!BBHIHHI", s.recv(16))
    if result:
        raise OSError(f"NAT-PMP error {result}")
    return assigned


def listen_on(port):
    """Set qBittorrent's listening port when it differs. Needs its login off for localhost."""
    with urllib.request.urlopen(API + "preferences", timeout=10) as r:
        if json.load(r)["listen_port"] == port:
            return
    data = urllib.parse.urlencode({"json": json.dumps({"listen_port": port})}).encode()
    urllib.request.urlopen(API + "setPreferences", data, timeout=10).close()
    print(f"port-forward: qBittorrent now listens on {port}", flush=True)


def main():
    port = 1  # any
    while True:
        try:
            port = map_port(TCP, map_port(UDP, port))
            listen_on(port)
            time.sleep(45)
        except (OSError, ValueError, struct.error) as e:
            print(f"port-forward: {e}", flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
