#!/usr/bin/env python3
# Self-test for ansible/services/data/qbittorrent/port-forward.py. Run with `just docs-test`.
import http.server
import importlib.util
import json
import pathlib
import socket
import struct
import threading
import unittest
import urllib.parse

PATH = pathlib.Path(__file__).resolve().parent.parent / "ansible/services/data/qbittorrent/port-forward.py"
spec = importlib.util.spec_from_file_location("port_forward", PATH)
pf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pf)


class PortForward(unittest.TestCase):
    def gateway(self, result, assigned):
        """A NAT-PMP gateway that answers one request; returns the list the request lands in."""
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        server.bind(("127.0.0.1", 0))
        pf.GATEWAY = server.getsockname()
        seen = []

        def answer():
            data, peer = server.recvfrom(64)
            seen.append(struct.unpack("!BBHHHI", data))
            server.sendto(struct.pack("!BBHIHHI", 0, 128 + seen[0][1], result, 7, 0, assigned, 60), peer)
            server.close()

        thread = threading.Thread(target=answer)
        thread.start()
        self.addCleanup(thread.join)
        return seen

    def test_maps_a_port(self):
        seen = self.gateway(0, 41234)
        self.assertEqual(pf.map_port(pf.TCP, 1), 41234)
        self.assertEqual(seen, [(0, 2, 0, 0, 1, 60)])

    def test_refused(self):
        self.gateway(2, 0)
        with self.assertRaises(OSError):
            pf.map_port(pf.UDP, 1)

    def test_sets_the_port_only_when_it_differs(self):
        prefs, posts = {"listen_port": 1}, []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(prefs).encode())

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                posts.append(json.loads(urllib.parse.parse_qs(body)["json"][0]))
                prefs.update(posts[-1])
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        pf.API = f"http://127.0.0.1:{server.server_port}/"
        pf.listen_on(41234)
        pf.listen_on(41234)
        self.assertEqual(posts, [{"listen_port": 41234}])


if __name__ == "__main__":
    unittest.main()
