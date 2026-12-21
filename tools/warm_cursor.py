"""Keep the public CURS endpoint stable as the selected encoder changes."""
import select
import socket
import socketserver
import time


def relay(client, selected_port):
    with client:
        port = selected_port()
        if port is None:
            return
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=.3) as upstream:
                upstream.settimeout(.05)
                client.settimeout(.3)
                while selected_port() == port:
                    try:
                        data = upstream.recv(16384)
                    except TimeoutError:
                        continue
                    if not data or selected_port() != port:
                        break
                    client.sendall(data)
        except OSError:
            pass


def listener(address, allowed, selected_port):
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            if not allowed(self.client_address[0]):
                return
            client = self.request
            if not select.select([client], [], [], .12)[0]:
                relay(client, selected_port)  # legacy client sends no preamble
                return
            header = bytearray()
            deadline = time.monotonic() + .35
            try:
                while len(header) < 6:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return
                    client.settimeout(remaining)
                    chunk = client.recv(1)
                    if not chunk:
                        return
                    if chunk == bytes([10]):
                        value = header[2:]
                        if header.startswith(b'o ') and value.isdigit() and len(value) <= 2:
                            relay(client, lambda: selected_port(int(value)))
                        return
                    header.extend(chunk)
            except OSError:
                return

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True
        allow_reuse_address = False

    return Server(address, Handler)
