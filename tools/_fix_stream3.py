import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\tools\native_stream.py')
text = p.read_text(encoding='utf-8').replace(chr(13) + chr(10), chr(10))
lines = text.split(chr(10))

assert lines[263].strip().startswith('self.wfile.write(b\'%X'), lines[263]
assert lines[285].strip().startswith("self.wfile.write(b'0"), lines[285]

lines[285:288] = ["                self.wfile.write(b'0' + CRLF + CRLF)"]
lines[267:269] = ["                    self.wfile.write(CRLF)"]
lines[263:265] = ["                    self.wfile.write(('%X' % (len(au) + 12)).encode() + CRLF)"]

s = chr(10).join(lines)
p.write_text(s, encoding='utf-8')
import ast
ast.parse(s)
print('ok', len(lines), 'lines')
