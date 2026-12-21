import socket
import sys

port = int(sys.argv[1]) if len(sys.argv) > 1 else 5999
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(('0.0.0.0', port))
s.listen(5)
print('listening', port, flush=True)
conn, addr = s.accept()
print('accepted', addr, flush=True)
conn.close()
