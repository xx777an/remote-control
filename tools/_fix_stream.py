import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\tools\native_stream.py')
s = p.read_text(encoding='utf-8')
CR = chr(13)
LF = chr(10)
bad1 = "                    self.wfile.write(b'%X" + LF + "\\\\n' % (len(au) + 12))"
bad2 = "                    self.wfile.write(b'" + LF + "\\\\n')"
bad3 = "                self.wfile.write(b'0" + LF + "\\\\n" + LF + "\\\\n')"
fixed = 0
if bad1 in s:
    s = s.replace(bad1, "                    self.wfile.write(('%X' % (len(au) + 12)).encode() + CRLF)")
    fixed += 1
if bad2 in s:
    s = s.replace(bad2, "                    self.wfile.write(CRLF)")
    fixed += 1
if bad3 in s:
    s = s.replace(bad3, "                self.wfile.write(b'0' + CRLF + CRLF)")
    fixed += 1
if 'CRLF = bytes([13, 10])' not in s:
    s = s.replace("logpath = a.log", "CRLF = bytes([13, 10])\nlogpath = a.log", 1)
p.write_text(s, encoding='utf-8')
import ast
ast.parse(s)
print('fixed', fixed, 'bytes', len(s))
