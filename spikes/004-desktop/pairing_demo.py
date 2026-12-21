"""Local pairing acceptance fixture. No network, actual desktop capture or OS input."""
import os
import tempfile
import tkinter as tk
from hashlib import sha256
from pathlib import Path
from tkinter import ttk
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from device_grants import DeviceGrants
from device_identity import DeviceIdentity


class Demo:
    def __init__(self, path):
        self.grants = DeviceGrants(path)
        self.identity = DeviceIdentity(self.grants, uuid4())
        self._key = ec.generate_private_key(ec.SECP256R1())
        self.public = self._key.public_key().public_bytes(serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo)
        self.fingerprint = sha256(self.public).hexdigest()[:12].upper()
        self.peer = None
        self.lease = None

    def connect(self, scope='view'):
        challenge = self.identity.issue(self.public, scope)
        if challenge is None:
            return None
        proof = self._key.sign(challenge, ec.ECDSA(hashes.SHA256()))
        return self.identity.verify(challenge, proof)

    def approve_view(self):
        self.peer = self.identity.approve(self.public, control=False)
        self.lease = self.connect()
        return self.lease is not None

    def revoke(self):
        if self.peer is None:
            return False
        self.grants.revoke(self.peer)
        invalid = not self.grants.current(self.lease) and self.connect() is None
        self.lease = None
        return invalid


class PairingView:
    def __init__(self, root, demo):
        self.demo = demo
        root.title('远控配对测试（仅本机）')
        root.minsize(480, 285)
        body = ttk.Frame(root, padding=16)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='首次授权 / 一键重连 / 撤权').pack(anchor='w')
        ttk.Label(body, text='模拟设备指纹：' + demo.fingerprint).pack(anchor='w', pady=(4, 10))
        self.video = tk.Label(body, bg='#1e293b', fg='white', height=4)
        self.video.pack(fill='x')
        self.status = ttk.Label(body, text='未授权：已拒绝连接' if demo.connect() is None else '测试异常：未授权却连接成功')
        self.status.pack(anchor='w', pady=8)
        bar = ttk.Frame(body)
        bar.pack(anchor='w')
        self.approve = ttk.Button(bar, text='批准只看', command=self._approve)
        self.control = ttk.Button(bar, text='试一下控制', command=self._control, state='disabled')
        self.reconnect = ttk.Button(bar, text='一键重连', command=self._reconnect, state='disabled')
        self.revoke = ttk.Button(bar, text='撤销授权', command=self._revoke, state='disabled')
        for button in (self.approve, self.control, self.reconnect, self.revoke):
            button.pack(side='left', padx=(0, 5))
        ttk.Label(body, text='画面是合成示意，不会读取或控制 Windows 桌面。').pack(anchor='w', pady=(8, 0))

    def _approve(self):
        if not self.demo.approve_view():
            self.status['text'] = '测试异常：授权后连接失败'
            return
        self.approve['state'] = 'disabled'
        for button in (self.control, self.reconnect, self.revoke):
            button['state'] = 'normal'
        self.video.configure(text='合成测试画面', bg='#175472')
        self.status['text'] = '已连接：只看'

    def _control(self):
        self.status['text'] = ('控制已拒绝：当前权限为只看' if self.demo.connect('control') is None
                               else '测试异常：只看设备获得了控制权限')

    def _reconnect(self):
        self.demo.lease = self.demo.connect()
        self.status['text'] = '已重连：只看' if self.demo.lease is not None else '重连失败'

    def _revoke(self):
        verified = self.demo.revoke()
        self.video.configure(text='', bg='#1e293b')
        for button in (self.control, self.reconnect, self.revoke):
            button['state'] = 'disabled'
        self.status['text'] = ('已撤权：连接断开，旧设备不能重连' if verified
                               else '测试异常：未确认旧设备被拒绝')


def main():
    scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes' / 'cache' / 'scratch'
    with tempfile.TemporaryDirectory(prefix='pairing-demo-', dir=scratch) as workspace:
        root = tk.Tk()
        PairingView(root, Demo(Path(workspace) / 'pairing.sqlite'))
        root.mainloop()


if __name__ == '__main__':
    main()
