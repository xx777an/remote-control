import struct
import sys

d = open(sys.argv[1], 'rb').read()
i = 0
n = 0
while i + 12 <= len(d) and n < 6:
    ln, pt = struct.unpack('<IQ', d[i:i+12])
    i += 12
    if ln == 0:
        continue
    au = d[i:i+ln]
    i += ln
    types = []
    j = 0
    while j + 4 < len(au):
        if au[j] == 0 and au[j+1] == 0 and (au[j+2] == 1 or (au[j+2] == 0 and au[j+3] == 1)):
            hdr = j + (3 if au[j+2] == 1 else 4)
            if hdr < len(au):
                types.append(au[hdr] & 0x1F)
            j = hdr + 1
        else:
            j += 1
    print('AU %d len=%d pts=%d nals=%s first=%s' % (n, ln, pt, types, au[:6].hex()))
    n += 1
print('total bytes', len(d))
