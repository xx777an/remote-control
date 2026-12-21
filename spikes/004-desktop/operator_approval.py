"""Local approval prompt for one device in the short-lived 147 test fixture."""
import hashlib
import json
import re
import sys
import tkinter as tk
from tkinter import ttk
from time import monotonic


def request_details(public):
    if not isinstance(public, bytes) or not 1 <= len(public) <= 128:
        raise ValueError('expected a bounded public key')
    digest = hashlib.sha256(public).hexdigest().upper()
    return ('147kf-59', ' '.join(digest[idx:idx + 8] for idx in range(0, len(digest), 8)))


class ApprovalPanel:
    def __init__(self, root, details, conclude, *, seconds, clock=monotonic):
        if type(seconds) is not int or not 1 <= seconds <= 180:
            raise ValueError('expected bounded approval timeout')
        self.done = False
        deadline = clock() + seconds
        root.title('147kf-59 设备配对确认')
        frame = ttk.Frame(root, padding=18)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='是否允许以下设备加入本次局域网测试？').pack(anchor='w')
        self.name = ttk.Label(frame, text=details[0])
        self.name.pack(anchor='w', pady=(8, 0))
        ttk.Label(frame, text='设备公钥指纹：\n' + details[1], wraplength=530).pack(anchor='w', pady=(4, 8))
        ttk.Label(frame, text='仅验证只看权限，传固定消息。不读取屏幕，也不能控制电脑。').pack(anchor='w')
        self.status = ttk.Label(frame, text='等待本机批准。关闭窗口或超时视为拒绝。')
        self.status.pack(anchor='w', pady=(8, 8))
        buttons = ttk.Frame(frame)
        buttons.pack(anchor='w')

        def finish(reason):
            if self.done:
                return
            if reason == 'APPROVED_VIEW' and clock() >= deadline:
                reason = 'EXPIRED'
            self.done = True
            self.approve.state(['disabled'])
            self.deny.state(['disabled'])
            self.status['text'] = '已批准本次只看测试' if reason == 'APPROVED_VIEW' else '未批准本次测试'
            conclude(reason)

        self.approve = ttk.Button(buttons, text='批准本次只看', command=lambda: finish('APPROVED_VIEW'))
        self.approve.pack(side='left', padx=(0, 8))
        self.deny = ttk.Button(buttons, text='拒绝', command=lambda: finish('DENIED'))
        self.deny.pack(side='left')
        root.protocol('WM_DELETE_WINDOW', lambda: finish('CLOSED'))
        root.after(seconds * 1000, lambda: finish('EXPIRED'))


def main():
    cfg = json.loads(sys.stdin.buffer.readline(1024))
    key_hex = cfg['public']
    if not isinstance(key_hex, str) or not re.fullmatch(r'[0-9a-f]{2,256}', key_hex):
        raise ValueError('invalid public key field')
    root = tk.Tk()
    def close(decision):
        print(decision, flush=True)
        root.after_idle(root.destroy)
    ApprovalPanel(root, request_details(bytes.fromhex(key_hex)), close, seconds=cfg['seconds'])
    root.mainloop()


if __name__ == '__main__':
    main()
