"""Bounded visible-window controller. No login, background messages or private data access."""
import ctypes
from ctypes.wintypes import RECT
import time
from pathlib import Path
from PIL import Image, ImageChops
import win32gui as gui
import win32ui as ui
import win32con
import win32process

# 23x23 binary toolbar silhouettes at 120 DPI. No avatar, cover, or feed pixels.
MASKS=[Image.frombytes("1",(23,23),bytes.fromhex(s)).convert("L") for s in (
"000000003000001800001c0001fe00039c000618000c30601800301800301000103000103000183000181000101800301800300c00600600c003838001ff00003800000000",
"00000000100000380000780000fe0001ff0003ff8003ff8003ff8007ff8007ffc007ffc007ffc007ffc007ffc007ffc007ffc00fffe00fffe00fffe0001000000000000000",
"000000000000000000007c0000fe0001ff003ffff87ffffc7ffffc7f83fc7f01fc7f01fc7f01fc7f01fc7f01fc7f83fc7ffffc7ffffc7ffffc3ffff8000000000000000000")]
def locate(im):
    """Require a unique refresh/bell/camera group. Reject unfamiliar themes."""
    gray=im.convert('L')
    candidates=[]
    for white in (True,False):
        b=gray.point(lambda v:255 if (v>222 if white else v<50) else 0)
        p=b.load()
        for j in range(12,b.height-12):
            for i in range(165,b.width-105):
                if not (p[i+45,j] and p[i+82,j] and p[i+98,j] and not p[i+90,j]): continue
                if p[i,j] or not (p[i-8,j+1] or p[i-9,j+1]): continue
                if not (p[i+8,j+1] or p[i+9,j+1]) or not p[i+45,j+4]: continue
                errors=[ImageChops.difference(b.crop((i+k-11,j-11,i+k+12,j+12)),mask).histogram()[255]
                        for k,mask in zip([0,45,90],MASKS)]
                if sum(errors)<149 and max(errors)<76:
                    candidates.append((sum(errors),i,j))
    if not candidates:
        raise RuntimeError("未匹配朋友圈顶部三枚图标。请回到有封面的顶部，检查窗口缩放与遮挡")
    _,x,y=min(candidates)
    if any(abs(x-i)>3 or abs(y-j)>3 for _,i,j in candidates):
        raise RuntimeError("刷新位置不唯一")
    return x,y

def grab(x,y,width,height):
    dc=gui.GetDC(0)
    src=ui.CreateDCFromHandle(dc)
    mem=src.CreateCompatibleDC()
    bmp=ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src,width,height)
    old=mem.SelectObject(bmp)
    try:
        mem.BitBlt((0,0),(width,height),src,(x,y),win32con.SRCCOPY)
        return Image.frombytes("RGB",(width,height),bmp.GetBitmapBits(True),"raw","BGRX")
    finally:
        mem.SelectObject(old)
        gui.DeleteObject(bmp.GetHandle())
        mem.DeleteDC()
        gui.ReleaseDC(0,dc)

import win32api
def send(h, point, delta, guard):
    previous=win32api.GetCursorPos()
    try:
        if any(win32api.GetAsyncKeyState(k)&0x8000 for k in (1,2,4,16,17,18,27,91,92)):
            raise RuntimeError("键盘或鼠标正在使用，动作已取消")
        guard()
        win32api.SetCursorPos(point)
        time.sleep(.12)
        guard()
        if win32api.GetCursorPos()!=point or gui.GetAncestor(gui.WindowFromPoint(point),2)!=h:
            raise RuntimeError("光标或目标窗口变化，已停止")
        if delta:
            win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL,0,0,delta,0)
        else:
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP,0,0,0,0)
    finally:
        if win32api.GetCursorPos()==point:
            win32api.SetCursorPos(previous)

def get_exe(pid):
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    kernel.OpenProcess.restype=ctypes.c_void_p
    handle=ctypes.c_void_p(kernel.OpenProcess(0x1000,0,pid))
    if not handle:
        return ""
    try:
        name=ctypes.create_unicode_buffer(2048)
        length=ctypes.c_ulong(len(name))
        if kernel.QueryFullProcessImageNameW(handle,0,name,ctypes.byref(length)):
            return Path(name.value).name.lower()
    finally:
        kernel.CloseHandle(handle)
    return ""

def changed(a,b):
    if a.size!=b.size:
        return 1.
    return sum(ImageChops.difference(a,b).convert("L").histogram()[20:])/(a.width*a.height)

def visible_bounds(hwnd):
    # Per-monitor aware coordinates. GetWindowRect includes a non-visible resize
    # border that extends into the adjacent monitor for maximized windows.
    bounds=gui.GetWindowRect(hwnd)
    if ctypes.windll.user32.GetAwarenessFromDpiAwarenessContext(
            ctypes.windll.user32.GetThreadDpiAwarenessContext())!=2:
        return bounds
    r=RECT()
    status=ctypes.windll.dwmapi.DwmGetWindowAttribute(
        ctypes.c_void_p(hwnd),9,ctypes.byref(r),ctypes.sizeof(r))
    if status==0 and r.left<r.right and r.top<r.bottom:
        return r.left,r.top,r.right,r.bottom
    return bounds

def locate_window():
    wins=[]
    def inspect(h,_):
        if not gui.IsWindowVisible(h) or gui.IsIconic(h):return
        if gui.GetWindowText(h) not in ("微信","Weixin","WeChat","朋友圈","Moments"):return
        pid=win32process.GetWindowThreadProcessId(h)[1]
        if get_exe(pid) in ("weixin.exe","wechat.exe"):
            wins.append((h,pid))
    gui.EnumWindows(inspect,None)
    if not wins:
        raise RuntimeError("没有可见的微信窗口。请从任务栏或托盘打开微信主窗口，最大化后进入朋友圈。")
    if len(wins)>1:
        raise RuntimeError("检测到多个微信窗口。请关闭单独的预览或分离窗口，只保留一个微信主窗口。")
    return wins[0]

class Desktop:
    def __init__(self,stop):
        self.stop=stop
        self.h,self.pid=locate_window()
        self.x,self.y=gui.ClientToScreen(self.h,(0,0))
        _,_,self.w,self.height=gui.GetClientRect(self.h)
        self.scale=ctypes.windll.user32.GetDpiForWindow(self.h)/120.
        if not .75<=self.scale<=1.65 or self.w<self.px(420) or self.height<self.px(480):
            raise RuntimeError("窗口过小或缩放不支持，优先尝试 Windows 125%")
        self.guard()
        self.rx,self.ry=self.icons()
        right=min(self.w-self.px(6),self.rx+self.px(130))
        left=max(self.px(75),self.w+self.px(75)-right)
        if right-left<self.px(300) or right-left>self.px(800):
            raise RuntimeError("无法确认内容栏边界，请切换至标准布局")
        self.box=left,self.ry+self.px(30),right-left,self.height-self.ry-self.px(40)
        self.check_header()

    def px(self,n):return round(n*self.scale)

    def icons(self):
        bar=grab(self.x,self.y,self.w,self.px(115))
        x,y=locate(bar.resize((round(self.w/self.scale),115)))
        if not 43<=y<=92:
            raise RuntimeError("刷新按钮高度异常")
        return self.px(x),self.px(y)

    def guard(self):
        if self.stop.is_set() or win32api.GetAsyncKeyState(27)&0x8000:
            raise InterruptedError("停止")
        h=self.h
        if (not gui.IsWindow(h) or gui.IsIconic(h) or not gui.IsWindowVisible(h)
            or win32process.GetWindowThreadProcessId(h)[1]!=self.pid
            or gui.GetWindowText(h) not in ("微信","Weixin","WeChat","朋友圈","Moments")
            or gui.GetClientRect(h)!=(0,0,self.w,self.height)
            or gui.ClientToScreen(h,(0,0))!=(self.x,self.y)):
            raise RuntimeError("窗口已变化或不可见")
        # Reject overlapping top-level windows before reading the feed.
        other=gui.GetWindow(h,win32con.GW_HWNDPREV)
        while other:
            if gui.IsWindowVisible(other) and not gui.IsIconic(other):
                l,t,r,b=visible_bounds(other)
                if min(r,self.x+self.w)-max(l,self.x)>0 and min(b,self.y+self.height)-max(t,self.y)>0:
                    cloaked=ctypes.c_int(0)
                    ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(other),14,ctypes.byref(cloaked),4)
                    if not cloaked.value:
                        raise RuntimeError("微信被其他窗口遮挡，请移开遮挡后重试")
            other=gui.GetWindow(other,win32con.GW_HWNDPREV)
        for i in (24,self.w//2,self.w-20):
            for j in (60,self.height//2,self.height-20):
                at=gui.WindowFromPoint((self.x+i,self.y+j))
                if not at or gui.GetAncestor(at,2)!=h:
                    raise RuntimeError("屏幕不可用或窗口被遮挡")
        nav=grab(self.x+self.px(15),self.y+self.px(300),self.px(45),self.px(45)).resize((45,45))
        green=sum(1 for r,g,b in nav.get_flattened_data() if g>110 and r<45 and b<140 and g>b)
        if not 285<=green<=580:
            raise RuntimeError("未识别到选中的朋友圈导航")

    def check_header(self):
        self.guard()
        x,y=self.icons()
        if max(abs(x-self.rx),abs(y-self.ry))>2:
            raise RuntimeError("朋友圈按钮位置变化")

    def read(self):
        self.check_header()
        left,top,w,height=self.box
        frame=grab(self.x+left,self.y+top,w,height)
        self.guard()
        return frame

    def refresh(self):
        send(self.h,(self.x+self.rx,self.y+self.ry),0,self.check_header)

    def turn(self,direction=1):
        left,top,w,height=self.box
        send(self.h,(self.x+left+w//2,self.y+top+height//2),-360*direction,self.check_header)

