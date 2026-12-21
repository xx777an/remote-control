import struct
import sys

src, dst = sys.argv[1], sys.argv[2]
d = open(src, 'rb').read()
i = 0
n = 0
empty = 0
out = open(dst, 'wb')
first = None
while i + 12 <= len(d):
    ln, pt = struct.unpack_from('<IQ', d, i)
    i += 12
    if ln == 0:
        empty += 1
        continue
    if ln > (8 << 20) or i + ln > len(d):
        break
    au = d[i:i + ln]
    i += ln
    out.write(au)
    if first is None:
        first = au[:8].hex()
    n += 1
out.close()
print('aus', n, 'empty', empty, 'wrote', dst, 'first', first)
