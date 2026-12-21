"""Bounded in-memory single-frame preview. CLI displays synthetic data only."""
from vm_frame import SIZE

WIDTH, HEIGHT = 640, 360


def rgb_pixels(bgra):
    if len(bgra) != SIZE:
        raise ValueError('unexpected frame size')
    rgb = bytearray(WIDTH * HEIGHT * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = bgra[2::4], bgra[1::4], bgra[0::4]
    return rgb


def display(bgra, *, fixture=False):
    import tkinter as tk

    rgb = rgb_pixels(bgra)
    root = None
    try:
        root = tk.Tk()
        root.title('RemoteControl-Win11 | ' + ('Synthetic preview' if fixture else 'Sign-in preview'))
        image = tk.PhotoImage(master=root, data=b'P6\n640 360\n255\n' + rgb, format='PPM')
        if fixture:
            center = ((HEIGHT // 2) * WIDTH + WIDTH // 2) * 4
            if tuple(image.get(WIDTH // 2, HEIGHT // 2)) != (bgra[center + 2], bgra[center + 1], bgra[center]):
                raise ValueError('preview pixel mismatch')
        label = tk.Label(root, image=image)
        seen = False

        def expose(_event):
            nonlocal seen
            if not seen and label.winfo_viewable():
                seen = True
                print('HOST_PREVIEW_EXPOSED', flush=True)
                root.after(1500 if fixture else 5000, root.destroy)

        root.bind('<Expose>', expose)
        label.pack()
        root.after(7000, root.destroy)
        root.mainloop()
        if not seen:
            raise RuntimeError('preview was not exposed')
    finally:
        rgb[:] = bytes(len(rgb))
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass
    print('HOST_PREVIEW_CLOSED', flush=True)


if __name__ == '__main__':
    display(bytes([66, 33, 22, 255]) * (SIZE // 4), fixture=True)
