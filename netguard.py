"""A tiny local proxy that lets the sandbox browser reach the public internet only.

All browser traffic goes through it, so web pages (and the AI) cannot reach this PC,
the router or other devices on the home network, even through redirects.
"""
import ipaddress
import select
import socket
import socketserver
import threading
from urllib.parse import urlsplit


class Blocked(Exception):
    pass


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


def resolve_public(host: str, port: int):
    """Addresses for host, refusing it if any of them is private or local."""
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not found or not all(is_public(item[4][0]) for item in found):
        raise Blocked(host)
    return found


def _connect(host, port):
    error = OSError("no address")
    for family, kind, proto, _, address in resolve_public(host, port):
        sock = socket.socket(family, kind, proto)
        sock.settimeout(15)
        try:
            sock.connect(address)  # connect to the address that was checked
            return sock
        except OSError as failure:
            sock.close()
            error = failure
    raise error


def _relay(a, b):
    while True:
        ready, _, _ = select.select([a, b], [], [], 120)
        if not ready:
            return
        for source in ready:
            data = source.recv(65536)
            if not data:
                return
            (b if source is a else a).sendall(data)


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        client, remote = self.request, None
        client.settimeout(30)
        try:
            head = b""
            while b"\r\n\r\n" not in head:
                data = client.recv(4096)
                if not data or len(head) > 65536:
                    return
                head += data
            head, _, extra = head.partition(b"\r\n\r\n")
            lines = head.split(b"\r\n")
            method, target, version = lines[0].decode("latin-1").split(" ", 2)
            if method == "CONNECT":
                url = urlsplit("//" + target)
                remote = _connect(url.hostname, url.port or 443)
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            else:
                url = urlsplit(target)
                if url.scheme not in ("http", "ws") or not url.hostname:
                    raise Blocked(target)
                remote = _connect(url.hostname, url.port or 80)
                path = (url.path or "/") + (f"?{url.query}" if url.query else "")
                upgrade = any(l.lower().startswith(b"upgrade:") for l in lines[1:])
                kept = [l for l in lines[1:] if not l.lower().startswith(b"proxy-")
                        and (upgrade or not l.lower().startswith(b"connection:"))]
                if not upgrade:  # one request per connection, so each host is checked
                    kept.append(b"Connection: close")
                request = [f"{method} {path} {version}".encode("latin-1")] + kept
                remote.sendall(b"\r\n".join(request) + b"\r\n\r\n")
            if extra:
                remote.sendall(extra)
            client.settimeout(None)
            remote.settimeout(None)
            _relay(client, remote)
        except Blocked:
            self._reply(b"403 Forbidden", b"JARVIS sandbox: local network addresses are blocked.")
        except (OSError, ValueError, UnicodeError):
            self._reply(b"502 Bad Gateway", b"JARVIS sandbox: could not reach that site.")
        finally:
            if remote:
                remote.close()

    def _reply(self, status, text):
        try:
            self.request.sendall(b"HTTP/1.1 " + status + b"\r\nContent-Type: text/plain\r\n"
                                 b"Connection: close\r\nContent-Length: "
                                 + str(len(text)).encode() + b"\r\n\r\n" + text)
        except OSError:
            pass


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


class GuardProxy:
    def __init__(self):
        self._server = None

    def start(self) -> str:
        if not self._server:
            self._server = _Server(("127.0.0.1", 0), _Handler)
            threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
