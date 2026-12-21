"""TCP_NODELAY on the input channel: Nagle + delayed ACK can add ~200 ms to a click."""
import pathlib

# client
p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\patch_input.py')
s = p.read_text(encoding='utf-8')
if 'TCP_NODELAY' not in s:
    s = s.replace("""    g_in = sk;
    printf("input sink connected""", """    { int one = 1; setsockopt(sk, IPPROTO_TCP, TCP_NODELAY, (const char*)&one, sizeof(one)); }
    g_in = sk;
    printf("input sink connected""", 1)
    p.write_text(s, encoding='utf-8')
    print('client nodelay added')

# server
q = pathlib.Path(r'C:\hermes\projects\remote-control\tools\input_server.py')
t = q.read_text(encoding='utf-8')
if 'TCP_NODELAY' not in t:
    t = t.replace("""def serve(conn, addr, stats):
    conn.settimeout(30)""", """def serve(conn, addr, stats):
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    conn.settimeout(30)""", 1)
    q.write_text(t, encoding='utf-8')
    print('server nodelay added')
