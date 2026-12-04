"""Keyboard-accessible tab controls with animated moves and pointer reordering."""
import ctypes
import tkinter as tk

BASE = "#171a20"
TILE = "#2b3039"
WIDTH = 152


def mix(a,b,amount):
    return "#"+"".join(f"{round(int(a[i:i+2],16)*(1-amount)+int(b[i:i+2],16)*amount):02x}"
                       for i in (1,3,5))


class TabStrip(tk.Canvas):
    def __init__(self,parent,choose,move,close):
        super().__init__(parent,height=44,bg=BASE,highlightthickness=0)
        self.choose,self.move,self.close_tab = choose,move,close
        self.items = {}
        self.order = []
        self.active = self.hovered = self.pressed = None
        self.dragging = False
        self.timer = None
        self.motion = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042,0,ctypes.byref(self.motion),0)
        self.bind("<MouseWheel>",self.wheel)

    def wheel(self,e):
        self.xview_scroll(-1 if e.delta>0 else 1,"units")
        return "break"

    def hover(self,key):
        self.hovered = key
        self.animate()

    def render(self,entries,selected):
        old = self.active
        self.active = selected
        self.order = [key for key,_,_ in entries]
        for key in self.items.keys()-set(self.order):
            widget,window,*_ = self.items.pop(key)
            widget.destroy()
            self.delete(window)
            if self.pressed==key:
                self.pressed=None
        for index,(key,title,accent) in enumerate(entries):
            if key not in self.items:
                b=tk.Button(self,bd=0,relief="flat",anchor="w",font=("Segoe UI",10),bg=TILE,
                            padx=9,highlightthickness=1,highlightcolor="#f5f8ff",
                            cursor="hand2",takefocus=True,command=lambda k=key:self.choose(*k))
                w=self.create_window(index*WIDTH+2,4,width=WIDTH-5,height=34,anchor="nw",window=b)
                b.bindtags(("WorkspaceKeys",*b.bindtags()))
                self.items[key]=[b,w,accent,TILE]
                b.bind("<Enter>",lambda e,k=key:self.hover(k))
                b.bind("<Leave>",lambda e:self.hover(None))
                b.bind("<ButtonPress-1>",lambda e,k=key:self.press(k,e))
                b.bind("<B1-Motion>",lambda e,k=key:self.drag(k,e))
                b.bind("<ButtonRelease-1>",lambda e,k=key:self.release(k,e))
                b.bind("<Button-2>",lambda e,k=key:self.close_tab(*k))
                b.bind("<MouseWheel>",self.wheel)
            b,_,_,_=self.items[key]
            self.items[key][2]=accent
            b.configure(text=title[:23],highlightbackground=accent,
                        fg="#ffffff" if key==selected else "#d5dbe4")
        self.configure(scrollregion=(0,0,max(1,len(entries)*WIDTH),44))
        if selected in self.items and old!=selected:
            x=self.order.index(selected)*WIDTH
            start=self.canvasx(0)
            if x<start or x+WIDTH>start+self.winfo_width():
                self.xview_moveto(max(0,x-self.winfo_width()/2)/(WIDTH*len(entries)))
        self.animate()

    def animate(self):
        if self.timer is None:
            self.timer=self.after(1,self.frame)

    def frame(self):
        self.timer=None
        again=False
        for i,key in enumerate(self.order):
            b,w,accent,current=self.items[key]
            target=mix(TILE,accent,.42 if key==self.active else .25 if key==self.hovered else .08)
            new=mix(current,target,.35) if self.motion.value else target
            if new==current:
                new=target
            if current!=new:
                b.configure(background=new,activebackground=new)
                self.items[key][3]=new
            x=self.coords(w)[0]
            goal=i*WIDTH+2
            if not (self.dragging and key==self.pressed):
                x=goal if not self.motion.value or abs(goal-x)<2 else x+(goal-x)*.36
                self.coords(w,x,4)
            again |= new!=target or (abs(x-goal)>1 and key!=self.pressed)
        if again:
            self.timer=self.after(16,self.frame)

    def press(self,key,e):
        self.pressed,self.start,self.dragging=key,e.x_root,False
        self.items[key][0].focus_set()
        return "break"

    def drag(self,key,e):
        if self.pressed!=key or (not self.dragging and abs(e.x_root-self.start)<6):
            return "break"
        self.dragging=True
        local=e.x_root-self.winfo_rootx()
        if local<16 or local>self.winfo_width()-16:
            self.xview_scroll(-1 if local<16 else 1,"units")
        self.tag_raise(self.items[key][1])
        self.coords(self.items[key][1],self.canvasx(local)-WIDTH/2,4)
        index=max(0,min(len(self.order)-1,int(self.canvasx(local)//WIDTH)))
        if self.order.index(key)!=index:
            self.order.remove(key)
            self.order.insert(index,key)
            self.animate()
        return "break"

    def release(self,key,e):
        if self.pressed==key:
            dragged=self.dragging
            self.pressed,self.dragging=None,False
            if dragged:
                self.move(self.order.copy())
                self.animate()
            else:
                self.choose(*key)
        return "break"
