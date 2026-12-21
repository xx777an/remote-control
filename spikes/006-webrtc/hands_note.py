import tkinter as tk,time,os
r=tk.Tk();r.title('xj-f · 临时便笺');r.geometry('820x530+2150+170');w=tk.Text(r,font=('Microsoft YaHei UI',16),wrap='word');w.pack(fill='both',expand=True);w.insert('1.0','这是 xj-f 上的真实窗口，可以拖动标题栏、滚动或打字。\n\n'+'\n'.join('第 %d 行　远程桌面试用'%i for i in range(1,100)));w.mark_set('insert','1.0');bar=tk.Canvas(r,height=3,highlightthickness=0);bar.pack(fill='x');line=bar.create_rectangle(0,0,20,3,fill='#54758a',outline='');
def tick():
 x=int(time.monotonic()*45)%800;bar.coords(line,x,0,x+20,3);r.after(16,tick)
import ctypes
r.update_idletasks();r.update();u=ctypes.windll.user32;hw=u.GetAncestor(r.winfo_id(),2);u.SetWindowPos(hw,0,2150,170,820,530,0x0040);r.update();tick();r.after(int(os.getenv('S32_FIXTURE_MS','63000')),r.destroy);r.mainloop()
