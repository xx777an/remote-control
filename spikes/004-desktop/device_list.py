"""Device list prototype: named devices, online state, one-click reconnect, revoke."""
import tkinter as tk
from tkinter import ttk


class DeviceList:
    def __init__(self, root, registry):
        self.root = root
        self.registry = registry
        self.lease = None
        self.status = tk.StringVar(value='未连接')
        root.title('远控设备列表（本机原型）')
        root.geometry('560x300+140+140')
        frame = ttk.Frame(root, padding=10)
        frame.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(frame, columns=('name', 'state', 'scope'), show='headings', height=8)
        for column, label, width in (('name', '设备', 220), ('state', '状态', 90), ('scope', '权限', 90)):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, anchor='w')
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', lambda _event: self.refresh_buttons())
        bar = ttk.Frame(frame)
        bar.pack(fill='x', pady=(8, 0))
        self.connect_button = ttk.Button(bar, text='连接', command=self.connect)
        self.rename_button = ttk.Button(bar, text='改名', command=self.rename)
        self.revoke_button = ttk.Button(bar, text='撤权', command=self.revoke)
        for button in (self.connect_button, self.rename_button, self.revoke_button):
            button.pack(side='left', padx=(0, 6))
        ttk.Label(bar, textvariable=self.status).pack(side='left', padx=10)
        self.name_entry = ttk.Entry(frame)
        self.name_entry.pack(fill='x', pady=(8, 0))
        self.reload()

    def reload(self):
        self.tree.delete(*self.tree.get_children())
        for device in self.registry.devices():
            state = '已撤权' if device.revoked else ('在线' if self.registry.online(device) else '离线')
            self.tree.insert('', 'end', iid=device.id.hex, values=(device.name, state, device.scope))
        self.refresh_buttons()

    def selected(self):
        picked = self.tree.selection()
        if not picked:
            return None
        for device in self.registry.devices():
            if device.id.hex == picked[0]:
                return device
        return None

    def refresh_buttons(self):
        device = self.selected()
        usable = device is not None and not device.revoked
        self.connect_button.state(['!disabled'] if usable else ['disabled'])
        self.rename_button.state(['!disabled'] if usable else ['disabled'])
        self.revoke_button.state(['!disabled'] if usable else ['disabled'])

    def connect(self):
        device = self.selected()
        if device is None:
            return
        lease = self.registry.connect(device.id, scope='control' if device.scope == 'control' else 'view')
        if lease is None:
            self.status.set('连接被拒绝')
        else:
            self.lease = lease
            self.status.set(f'已连接 {device.name}（{device.scope}）')
        self.reload()

    def rename(self):
        device = self.selected()
        if device is None:
            return
        name = self.name_entry.get().strip()
        if not name:
            self.status.set('名字不能为空')
            return
        try:
            self.registry.rename(device.id, name)
        except (ValueError, LookupError) as error:
            self.status.set(str(error))
            return
        self.status.set('已改名')
        self.reload()

    def revoke(self):
        device = self.selected()
        if device is None:
            return
        self.registry.revoke(device.id)
        self.lease = None
        self.status.set(f'已撤权 {device.name}')
        self.reload()


def main():
    from device_registry import DeviceRegistry
    import tempfile
    from pathlib import Path
    registry = DeviceRegistry(Path(tempfile.mkdtemp()) / 'demo.sqlite')
    registry.add('147kf-59', b'key-147', control=True, seen=0)
    registry.add('笔记本-安楠', b'key-laptop')
    root = tk.Tk()
    view = DeviceList(root, registry)
    view.tree.selection_set(view.tree.get_children()[0])
    root.mainloop()


if __name__ == '__main__':
    main()
