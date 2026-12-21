import tkinter as tk,ctypes,os
r=tk.Tk();r.title('Latency probe '+str(os.getpid()));r.geometry('400x260+2200+200');r.configure(bg='#501020');r.update();u=ctypes.windll.user32;u.SetWindowPos(u.GetAncestor(r.winfo_id(),2),0,2200,200,400,260,0x0040);r.bind('<ButtonPress-1>',lambda e:r.configure(bg='#10df20' if r.cget('bg')=='#501020' else '#501020'));r.after(30000,r.destroy)
import sys,threading,queue
q=queue.SimpleQueue()
def reader():
 while sys.stdin.buffer.read(1)==b'p':q.put(1)
def pump():
 if not q.empty():q.get();r.configure(bg='#10df20' if r.cget('bg')=='#501020' else '#501020')
 r.after(4,pump)
threading.Thread(target=reader,daemon=True).start();pump();r.mainloop()
