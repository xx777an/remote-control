import tkinter as tk,ctypes,os
r=tk.Tk();r.title('Latency probe '+str(os.getpid()));r.geometry('400x260+2200+200');r.configure(bg='#501020');r.update();u=ctypes.windll.user32;u.SetWindowPos(u.GetAncestor(r.winfo_id(),2),0,2200,200,400,260,0x0040);r.bind('<ButtonPress-1>',lambda e:r.configure(bg='#10df20' if r.cget('bg')=='#501020' else '#501020'));r.after(int(os.getenv('S32_FIXTURE_MS','30000')),r.destroy)
import sys,threading,queue
q=queue.SimpleQueue()
def reader():
 while b:=sys.stdin.buffer.read(1):q.put(b[0])
def pump():
 if not q.empty():
  n=q.get();
  if os.getenv('S32_MOTION')=='1':
   while not q.empty(): n=q.get()
   u.SetWindowPos(u.GetAncestor(r.winfo_id(),2),0,2200+2*n,200,400,260,0x0014)
  r.configure(bg='#%02x%02x%02x'%tuple(30+63*((n>>i)&3) for i in (4,2,0)))
 r.after(4,pump)
threading.Thread(target=reader,daemon=True).start();pump();r.mainloop()
