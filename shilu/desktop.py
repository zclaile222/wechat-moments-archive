"""Explicit foreground operation for an already visible Chinese Windows WeChat feed."""
import asyncio
import ctypes
import threading
import time
from dataclasses import dataclass
import numpy as np
from PIL import Image, ImageChops
import desktop_capture as d
from . import vision as v

class LayoutError(RuntimeError):pass

def dpi_aware():
    try:ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:ctypes.windll.shcore.SetProcessDpiAwareness(2)

def check_cancel(stop):
    if stop.is_set() or d.win32api.GetAsyncKeyState(27)&0x8000:
        stop.set()
        raise InterruptedError("已停止")

def mask_score(bar,rx,ry):
    if rx<12 or rx+102>bar.width or ry<12 or ry+12>bar.height:return 9999
    extract=bar.crop((rx-11,ry-11,rx+102,ry+12)).convert("L")
    best=9999
    for limit,white in ((210,True),(225,True),(130,True),(174,True),(88,True),(105,False),(70,False),(40,False),(150,False)):
        b=extract.point(lambda n:255 if (n>=limit if white else n<limit) else 0)
        dif=[ImageChops.difference(b.crop((k,0,k+23,23)),m).histogram()[255] for k,m in zip([0,45,90],d.MASKS)]
        if max(dif)<79:best=min(best,sum(dif))
    return best

def match_toolbar(bar):
    # Only accept a group of three distinct toolbar icons, never the circular icon alone.
    try:
        x,y=d.locate(bar)
        if 54<=y<=86:return x,y
    except RuntimeError:pass
    scores=[]
    for dy in (0,-1,1,-2,2):
        for dx in (0,-1,1,-2,2):
            x,y=bar.width-135+dx,70+dy
            score=mask_score(bar,x,y)
            if score<151:scores.append((score,x,y))
    if scores:
        _,x,y=min(scores)
        return x,y
    raise LayoutError("未识别到封面上的刷新、通知和相机图标。请将微信最大化并停在朋友圈顶部。")

def feed_title_center(bar):
    """Only an unambiguous feed title in the header can locate a new scrolled view."""
    start=max(80,bar.width//2-180)
    box=bar.crop((start,44,bar.width-165,98))
    centers=[]
    for a,b,c,e,s in asyncio.run(v.ocr_rects(box,2)):
        if s.replace(" ","")!="朋友圈" or not (36<=c-a<=87 and 11<=e-b<=34):continue
        x=start+(a+c)//2
        if abs(44+(b+e)//2-70)>9 or x<bar.width//2-10:continue
        if x-348<75 or x+348>bar.width-4:continue
        centers.append(x)
    return centers[0] if len(centers)==1 else None

def feed_structure(im):
    """Require two independent layout landmarks or an avatar with a matching timestamp row."""
    bg=v.background(im)
    if np.ptp(bg)>20 or 85<=bg.mean()<=175:return None
    normalized=v.standardize(im,im.height,bg)
    avatars=v.avatars(normalized)
    feet=v.footer_y(normalized)
    lines=v.dividers(normalized)
    if not (any(55<=f-a<im.height for a in avatars for f in feet)
            or any(24<=a-y<=38 for a in avatars for y in lines)
            or any(19<=y-f<=46 for f in feet for y in lines)):return None
    return [int(n) for n in bg]

def calibrate(sample,begin,top=432):
    """Find the first avatar and adjacent text in the header band, independently of sidebar width."""
    a=np.asarray(sample).astype('int16')
    y0=480-top
    pix=a[y0-14:y0+58:3,::4].reshape(-1,3)
    vals,cnt=np.unique(pix,axis=0,return_counts=True)
    bg=vals[cnt.argmax()]
    if cnt.max()<len(pix)*.30 or np.ptp(bg)>20:raise LayoutError("无法确认朋友圈的背景，未保存内容。请回到顶部并等待加载。")
    ink=(abs(a-bg)>10).any(axis=2)
    if bg.mean()<85:theme="深色"
    elif bg.mean()>175:theme="浅色"
    else:raise LayoutError("背景对比度不足，请切换微信默认主题并重试。")
    candidates=[]
    for u,w in v.ranges(ink[y0-4:y0+55].sum(axis=0)>23):
        if not 43<=w-u<=56:continue
        x=(u+w)//2-25
        if x<10 or x+200>sample.width:continue
        rows=v.ranges(ink[:,x+2:x+48].sum(axis=1)>11)
        valid=[(t,b) for t,b in rows if abs(t-y0)<=9 and 45<=b-t<=55]
        if not valid:continue
        t,b=valid[0]
        if ink[t:b,x+52:x+61].mean()>.12:continue
        if np.sum(ink[t:t+27,x+63:x+182])<12:continue
        if ink[t-12:t-3,x:x+46].mean()>.15:continue
        candidates.append((x+begin-30,top+t))
    if len(candidates)!=1:raise LayoutError("没有唯一定位到首条动态。请最大化微信、返回有封面的顶部，等待头像加载。")
    left,y=candidates[0]
    return left,y,[int(n) for n in bg],theme

@dataclass
class Screen:
    raw: Image.Image
    normal: Image.Image

class Window(d.Desktop):
    def guard(self):
        check_cancel(self.stop)
        at=d.gui.WindowFromPoint((self.x+self.w//2,self.y+self.height//2))
        if at:
            top=d.gui.GetAncestor(at,2)
            if top and d.gui.GetClassName(top)=="LockScreenInputOcclusionFrame":
                raise LayoutError("电脑已锁屏，已停止。请解锁并重新打开朋友圈。")
        return super().guard()

    def __init__(self,stop,emit=lambda s:None):
        self.stop=stop
        self.emit=emit
        self.h,self.pid=d.locate_window()
        self.x,self.y=d.gui.ClientToScreen(self.h,(0,0))
        _,_,self.w,self.height=d.gui.GetClientRect(self.h)
        self.scale=ctypes.windll.user32.GetDpiForWindow(self.h)/120.
        self.W,self.H=round(self.w/self.scale),round(self.height/self.scale)
        if not .78<=self.scale<=1.65 or self.W<842 or self.H<612:
            raise LayoutError("窗口过小或显示缩放超出范围。请最大化微信，建议使用 100% 至 150% 显示缩放。")
        self.top=105
        self.rows=self.H-116
        self.left=None
        self.rx=None
        self.tmpl=None
        self.previous=None
        self.max_return=200
        self.guard()

    def wait(self,seconds):
        until=time.monotonic()+seconds
        while True:
            check_cancel(self.stop)
            left=until-time.monotonic()
            if left<=0:return
            self.stop.wait(min(.07,left))

    def logical(self,l,t,r,b):
        raw=d.grab(self.x+self.px(l),self.y+self.px(t),self.px(r)-self.px(l),self.px(b)-self.px(t))
        return raw if raw.size==(r-l,b-t) else raw.resize((r-l,b-t),Image.Resampling.LANCZOS)

    def top_bar(self):
        self.guard()
        bar=self.logical(0,0,self.W,115)
        self.guard()
        return bar

    def has_title(self,bar):
        start=max(80,self.W//2-180) if self.left is None else self.left+220
        end=self.W-165 if self.left is None else self.left+475
        box=bar.crop((start,44,end,98))
        if self.tmpl is not None and self.tmpl.size==box.size and d.changed(box,self.tmpl)<.001:return True
        for a,b,c,e,s in asyncio.run(v.ocr_rects(box,2)):
            if s.replace(' ','')=='朋友圈':
                if self.left is not None and abs(start+(a+c)//2-self.left-348)>38:continue
                self.tmpl=box
                return True
        if self.left is not None:
            # Use the bundled line recognizer when Windows lacks the Chinese OCR component.
            from .lines import recognize_line
            patch=box.crop((67,6,189,46))
            ref=Image.new('RGB',(v.WIDTH,40),tuple(self.bg))
            ref.paste(patch)
            ref=v.standardize(ref,40,self.bg)
            word,confidence,agreement=recognize_line(ref,0,122)
            if word=="朋友圈" and confidence>.92 and agreement:
                self.tmpl=box
                return True
        return False

    def validate(self,top_only=False):
        self.guard()
        bar=self.top_bar()
        if self.rx is not None and mask_score(bar,self.rx,self.ry)<151:return
        if not top_only and self.has_title(bar):return
        raise LayoutError("朋友圈标题或工具栏已变化，已停止操作。请关闭预览并回到朋友圈。")

    def identify_scrolled(self,bar):
        # A previous run is optional. Always validate the current title and visible feed.
        prior=self.previous
        if prior and prior.get("client")==[self.w,self.height] and prior.get("dpi")==round(self.scale*120):
            crop=prior.get("crop",[])
            if len(crop)==4 and crop[1:]==[self.top,v.WIDTH,self.rows] and 75<=crop[0]<=self.W-v.WIDTH-4:
                self.left,self.bg=crop[0],prior['background']
                if self.has_title(bar):return True
                self.left=None
                self.tmpl=None
        cx=feed_title_center(bar)
        if cx is None:return False
        left=cx-v.WIDTH//2
        self.guard()
        shot=self.logical(left,self.top,left+v.WIDTH,self.top+self.rows)
        self.guard()
        bg=feed_structure(shot)
        if bg is None:return False
        self.left,self.bg=left,bg
        self.tmpl=None
        if not self.has_title(self.top_bar()):
            self.left=None
            return False
        return True

    def resume_cover(self):
        self.emit("已核对朋友圈标题和布局，正在向上返回封面…")
        old=None
        for n in range(self.max_return+2):
            self.validate()
            view=self.logical(self.left,self.top,self.left+v.WIDTH,self.top+min(380,self.rows))
            if old is not None and d.changed(old,view)<.001:break
            old=view
            self.turn(-1)
            if not n or (n+1)%5==0:self.emit(f"正在回到顶部，已向上滚动 {n+1} 次…")
            bar=self.top_bar()
            if mask_score(bar,self.W-135,70)<151 or not self.has_title(bar):
                match_toolbar(bar)
                self.left=None
                self.previous=None
                self.tmpl=None
                return self.locate_top(recover=True)
        raise LayoutError("暂未回到顶部，请将微信停在朋友圈封面。")

    def locate_top(self,*,recover=False):
        bar=self.top_bar()
        try:self.rx,self.ry=match_toolbar(bar)
        except LayoutError:
            if recover and self.identify_scrolled(bar):return self.resume_cover()
            raise LayoutError("未确认朋友圈位置。请在微信主窗口打开朋友圈，向上滚动到封面后重试。") from None
        start=max(77,self.W//2-420)
        limit=self.W-13
        part=self.logical(start,432,limit,555)
        self.guard()
        try:left,y,bg,theme=calibrate(part,start)
        except LayoutError:
            # The three toolbar icons can remain visible during the first part of a scroll.
            # Only correct this once, using a confirmed toolbar. A probe never sends input.
            if not recover or self.left is not None or abs(self.W-self.rx-135)>5:raise
            self.validate(True)
            self.emit("封面只露出了一部分，正在核对页面最上方…")
            self.turn(-1,480)
            return self.locate_top()
        if left<75 or left+v.WIDTH>self.W-4:
            raise LayoutError("内容栏宽度不足。请最大化微信，关闭右侧详情页。")
        # A header ending in the middle of the feed is a side panel, not a collection target.
        if self.rx+132<left+v.WIDTH-25:raise LayoutError("发现媒体预览或分屏，请先关闭右侧预览。")
        self.left,self.bg,self.theme,self.origin=left,bg,theme,y
        self.guard()
        sample=self.read()
        if not any(abs(i-(y-self.top))<6 for i in v.avatars(sample.normal)):
            raise LayoutError("未能复核首条动态的头像。未发送点击。")
        self.cover=sample.normal.crop((0,0,v.WIDTH,min(230,self.rows)))
        self.avatar=sample.normal.crop((28,y-self.top,83,y-self.top+50))
        return sample

    def read(self):
        self.validate()
        l=self.left
        raw=d.grab(self.x+self.px(l),self.y+self.px(self.top),self.px(l+v.WIDTH)-self.px(l),self.px(self.top+self.rows)-self.px(self.top))
        self.validate()
        normal=v.standardize(raw,self.rows,self.bg)
        return Screen(raw,normal)

    def turn(self,direction=1,delta=None):
        if direction not in (-1,1):raise ValueError("翻页方向异常")
        amount=delta or (600 if self.rows>=810 else 480 if self.rows>=690 else 360 if self.rows>=530 else 240)
        if amount not in (120,240,360,480,600):raise ValueError("滚动距离异常")
        x=self.left+580 if self.left is not None else round(self.W*.72)
        pt=(self.x+self.px(x),self.y+self.px(self.top+self.rows//2))
        old=d.win32api.GetCursorPos()
        self.wait(.13)
        if old!=d.win32api.GetCursorPos():raise LayoutError("检测到鼠标移动，停止翻页。请让出鼠标后重试。")
        d.send(self.h,pt,-direction*amount,self.validate)
        self.wait(.65)

    def refresh(self):
        # Triple icon check, cover and same stable window are all required.
        def guard():
            self.validate(True)
            p=self.logical(self.left,self.top,self.left+v.WIDTH,self.top+self.cover.height)
            p=v.standardize(p,self.cover.height,self.bg)
            if d.changed(p,self.cover)>.06:raise LayoutError("顶部封面变化，取消刷新。")
        guard()
        d.send(self.h,(self.x+self.px(self.rx),self.y+self.px(self.ry)),0,guard)
        self.wait(1.9)
        return self.locate_top()

    def restore_top(self,limit):
        for turn in range(limit+1):
            self.validate()
            current=self.logical(self.left,self.top,self.left+v.WIDTH,self.top+self.cover.height)
            if d.changed(v.standardize(current,self.cover.height,self.bg),self.cover)<.04:
                self.validate(True)
                return
            if turn==limit:break
            if turn==0 or (turn+1)%5==0:
                self.emit(f"正在返回封面，第 {turn+1} 次向上滚动…")
            self.turn(-1)
        raise LayoutError("未能确认回到封面，本轮已保存，不会再刷新。")

    def info(self):
        return dict(client=[self.w,self.height],dpi=round(self.scale*120),width=self.W,height=self.H,
                    crop=[self.left,self.top,v.WIDTH,self.rows],theme=self.theme,background=self.bg)

