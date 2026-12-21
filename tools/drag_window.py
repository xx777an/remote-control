"""A solid red topmost window for the drag probe (runs its own mainloop)."""
import tkinter as tk

win = tk.Tk()
win.title('drag-probe-target')
win.geometry('420x300+300+300')
win.configure(bg='#ff0000')
win.attributes('-topmost', True)
tk.Label(win, text='DRAG PROBE', bg='#ff0000', fg='#ffffff',
         font=('Consolas', 30)).pack(expand=True)
win.after(30000, win.destroy)
win.mainloop()
