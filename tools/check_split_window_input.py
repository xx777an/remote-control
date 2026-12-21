"""Three real viewers on a private station, production routing to a recording sink only."""
import ctypes as c
import socketserver
from threading import Thread
from warm_input import InputRoute, InputOwner


def split_windows(viewer, root, env):
    from check_native_viewer_window import (wait, native_shell, menu_command, send, owned_window,
        title, to_screen, w, u, bind, require, WM_CLOSE, WM_SYSCOMMAND)
    rects = {0:(0,0,1920,1080), 1:(-1200,0,1200,800), 2:(200,-900,900,900)}
    received = []
    router = InputOwner(InputRoute(lambda:0, rects.get, lambda cmd,s:received.append((cmd,s.get('_rect'))), lambda s:None), lambda s:None)
    class Sink(socketserver.StreamRequestHandler):
        def handle(self):
            state = {}
            try:
                for line in self.rfile: router(line.decode('ascii').strip(),state)
            except ConnectionError: pass
            finally: router.disconnect(state)
    class Probe:
        def exercise(self,root,pid,h,done,served):
            windows = [(pid,h)]
            try:
                for i,label in ((1,'显示屏二'),(2,'显示屏三')):
                    _,cmd = menu_command(h,'拆分显示屏',label)
                    send(pid,h,WM_SYSCOMMAND,cmd)
                    logfile = root / f'native.json.display-{i}.log'
                    wait(lambda: logfile.exists() and b'decode_mode=d3d11 ' in logfile.read_bytes() and f'/live?n={i}' in served,'detached decode')
                    def child():
                        for mark in root.glob('volume.window-*.live'):
                            cp=int(mark.name.split('-')[-1].split('.')[0]); ch=owned_window(cp)
                            if ch and title(ch)==label: return cp,ch
                    windows.append(wait(child,'owned detached window'))
                print('PASS: three simultaneous viewer HWNDs and three independent decoded streams',flush=True)
                for i in (0,2,1,0,1,2):
                    cp,ch=windows[i]; packed=lambda x,y:(x&65535)|((y&65535)<<16)
                    foreground=bind(u,'GetForegroundWindow',w.HWND)
                    activate=bind(u,'SetForegroundWindow',w.BOOL,w.HWND)
                    if foreground()!=ch and not activate(ch):
                        raise RuntimeError('private station cannot grant foreground to test viewer; input not verified')
                    wait(lambda:foreground()==ch,'foreground ownership before test click')
                    start=len(received)
                    send(cp,ch,0x201,1,packed(160,150));send(cp,ch,0x202,0,packed(160,150))
                    wait(lambda:('b 0 u',rects[i]) in received[start:],'click on expected output '+str(i))
                    at=w.POINT(220,160);require(to_screen(ch,c.byref(at)))
                    start=len(received);send(cp,ch,0x20a,120<<16,packed(at.x,at.y))
                    wait(lambda:('w 1',rects[i]) in received[start:],'wheel on expected output '+str(i))
                    actions=[(cmd,r) for cmd,r in received[start:] if cmd.startswith(('p ','w '))]
                    assert len(actions)>=2 and actions[-2][0].startswith('p ') and all(r==rects[i] for _,r in actions),actions
                print('PASS: click and wheel reached the expected screen for 0,2,1,0,1,2',flush=True)
            finally:
                for cp,ch in reversed(windows):
                    if owned_window(cp)==ch: send(cp,ch,WM_CLOSE)
                wait(lambda:done(0) is not None,'viewer exited')
    with socketserver.ThreadingTCPServer(('127.0.0.1',0),Sink) as server:
        probe=Probe();probe.addr='127.0.0.1:'+str(server.server_address[1]);thread=Thread(target=server.serve_forever);thread.start()
        try: native_shell(viewer,root,env,probe)
        finally: server.shutdown();thread.join()
