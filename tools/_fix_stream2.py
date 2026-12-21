import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\tools\native_stream.py')
lines = p.read_text(encoding='utf-8').split(chr(10))
out = []
i = 0
while i < len(lines):
    if lines[i].strip() == "CRLF = b'":
        i += 3
        continue
    out.append(lines[i])
    i += 1
s = chr(10).join(out)
if 'CRLF = bytes([13, 10])' not in s:
    s = s.replace('logpath = a.log', 'CRLF = bytes([13, 10])' + chr(10) + 'logpath = a.log', 1)
p.write_text(s, encoding='utf-8')
import ast
ast.parse(s)
print('ok lines', len(out), 'bytes', len(s))
