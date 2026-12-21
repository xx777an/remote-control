import json, sys, threading, unittest, urllib.request, urllib.error
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "spikes" / "windows-client-lan"))
sys.path.insert(0, str(ROOT / "tools"))
from http.server import ThreadingHTTPServer
import rtc_wake
import rtc_directory as d

class WakeTest(unittest.TestCase):
    def test_packet(self):
        p = rtc_wake.magic_packet('AA-BB-CC-DD-EE-FF')
        self.assertEqual(len(p), 102)
        self.assertEqual(p[:6], b'\xff' * 6)
        self.assertEqual(p[6:12], bytes.fromhex('AABBCCDDEEFF'))
        self.assertEqual(p[96:], bytes.fromhex('AABBCCDDEEFF'))
    def test_bad_mac(self):
        with self.assertRaises(ValueError):
            rtc_wake.magic_packet('zz:bb:cc:dd:ee:ff')
    def test_local_mac(self):
        mac = rtc_wake.local_mac()
        self.assertTrue(mac is None or rtc_wake.normalize_mac(mac) == mac)
    def test_directory_wake(self):
        d.WAKE.clear(); d.WAKE_LAST.clear()
        mac = 'AA:BB:CC:DD:EE:FF'; tok = 'a' * 64
        d.WAKE['123456789'] = (mac, tok)
        sent = []
        old = d._send_wake
        d._send_wake = lambda m: sent.append(m) or 1
        srv = ThreadingHTTPServer(('127.0.0.1', 0), d.Handler); srv.daemon_threads = True
        th = threading.Thread(target=srv.serve_forever, daemon=True); th.start()
        base = 'http://127.0.0.1:%d/rtc-dir/wake' % srv.server_address[1]
        def post(obj):
            req = urllib.request.Request(base, data=json.dumps(obj).encode(), headers={'Content-Type': 'application/json'})
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())
        try:
            self.assertEqual(post({'code': '123456789', 'token': tok})[0], 200)
            self.assertEqual(sent, [mac])
            self.assertEqual(post({'code': '123456789', 'token': 'b' * 64})[0], 403)
            self.assertEqual(post({'code': '123456780', 'token': tok})[0], 403)
            self.assertEqual(post({'code': 'bad', 'token': tok})[0], 400)
        finally:
            srv.shutdown(); srv.server_close(); d._send_wake = old

if __name__ == '__main__':
    unittest.main()
