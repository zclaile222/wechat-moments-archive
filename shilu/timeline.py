"""One ordered collection. Original PNGs stay under the private library only."""
import asyncio
import datetime as dt
from functools import lru_cache
from pathlib import Path
import shutil
import numpy as np
from PIL import Image
from .files import Issue,now,digest,save,read,safe_rel,child
from .desktop import Screen,check_cancel
from . import vision as v

def close_to(seq,y,tol=3):
    return next((i for i in seq if abs(y-i)<=tol),None)

def matching(known,y):
    return close_to(known,y) is not None

class Timeline:
    def __init__(self,folder,stop,emit,*,source="现场",timeout=0):
        self.stage=folder
        self.stop,self.emit=stop,emit
        self.source=source
        self.frames=[]
        self.starts=[]
        self.dividers=[]
        self.markers={}
        self.last=None
        self.boundary=None
        self.day=None
        self.warnings=[]
        self.reason="未读到跨日标记"
        self.info={}
        self.refreshed=False
        self.moves=0
        self.truncated=0
        self.height=0
        self.timeout=timeout
        self.safety=0
        self.seq=[]
        self.repeat=False

    def check(self):
        if self.source=="现场":check_cancel(self.stop)
        if self.stop.is_set():raise InterruptedError("停止")

    def put(self,shot,at):
        self.check()
        im=shot.normal
        if self.day is None:
            self.day=at.date()
            self.height=im.height
        if at.date()!=self.day:
            self.reason="采集时跨越午夜，本轮停在前一天最后一屏。"
            return 'end'
        if self.last is not None:
            match=v.align(self.last,im)
            if match is None:return 'gap'
            shift,score=match
            if not shift:return 'static'
            pos=self.frames[-1]['pos']+shift
        else:shift=pos=score=0
        if shutil.disk_usage(self.stage).free<180*1024**2:
            self.reason="磁盘可用空间不足，已停止翻页。"
            return 'end'
        for seq,fn in ((self.starts,v.avatars),(self.dividers,v.dividers)):
            for y in fn(im):
                if y<3 or (fn==v.avatars and y+50>=im.height-2):continue
                if not matching(seq,pos+y):seq.append(pos+y)
        for y in v.footer_y(im):
            self.check()
            mark=pos+y
            if any(-6<mark-z<46 for z in self.starts):continue
            near=close_to(self.markers,mark)
            if near is not None and self.markers[near]['votes']>=2:continue
            label,votes,group=asyncio.run(v.clock_read(im,y,at))
            k=near if near is not None else mark
            rec=dict(label=label,votes=votes,group=group,at=at.isoformat(timespec="seconds"),screen=len(self.frames)+1)
            if near is None or votes>self.markers[near]['votes']:self.markers[k]=rec
            if group=='earlier' and votes>=2:
                self.boundary=k
                self.reason=f"已翻至“{label}”，未保留该条及更早内容。"
                break
        self.starts.sort()
        self.dividers.sort()
        self.last=im
        idx=len(self.frames)
        native=self.stage/f'{idx:05}.png'
        shot.raw.save(native,compress_level=2)
        self.frames.append(dict(at=at.isoformat(timespec="seconds"),pos=pos,shift=shift,score=round(score,5),
                                file=native.name,raw=list(shot.raw.size)))
        self.emit(f"已接上第 {idx+1} 屏　·　识别到 {len(self.markers)} 个时间栏")
        if self.boundary is not None:return 'end'
        if pos>self.height*3 and not self.markers:
            self.reason="无法稳定识别时间栏，已停止。建议使用深色主题和 125% 缩放。"
            return 'end'
        if pos>self.height*2+max(self.markers or [0]) and len(self.frames)>5:
            self.reason="连续多屏未见新的时间栏。请查看原画面确认是否有缺口。"
            return 'end'
        return 'more'

    def pairs(self):
        # One avatar per post. Require a separate timestamp button, or explicitly mark a gap.
        if not self.frames:raise Issue("尚未取得可用的朋友圈画面。")
        bottom=min(self.frames[-1]['pos']+self.height,getattr(self,'replay_cut',10**10))
        starts=sorted(self.starts)
        for f,m in sorted(self.markers.items()):
            if m['votes']<2:continue
            pre=max((t for t in starts if t+46<f),default=-1)
            prev=max((x for x in self.markers if x<f and self.markers[x]['votes']>=2),default=-1)
            if pre<=prev:
                divider=max((d for d in self.dividers if prev<d<f-73),default=-1)
                if divider>=0 and not matching(starts,divider+30):
                    starts.append(divider+30)
                    self.warnings.append('有头像不清的动态，已依据分隔线定位。')
        starts.sort()
        cut=bottom
        if self.boundary is not None:
            lastbefore=max((f for f in self.markers if f<self.boundary),default=0)
            earlier=[t for t in starts if lastbefore<t<self.boundary-43]
            if earlier:cut=max(0,earlier[-1]-30)
            else:
                divider=next((d for d in self.dividers if lastbefore<d<self.boundary-45),None)
                cut=divider if divider is not None else min(bottom,lastbefore+22) if lastbefore else 0
                self.warnings.append("跨日处未识别到头像，已在上一条结束处截断。")
        selected=[]
        for i,a in enumerate(starts):
            if a>=cut:break
            nxt=starts[i+1] if i+1<len(starts) else bottom+30
            end=min(nxt-30,cut)
            feet=[f for f in sorted(self.markers) if a+45<=f<=end-16 and f!=self.boundary]
            if not feet:
                if end-a>58:self.warnings.append("有未完整显示或缺少时间栏的动态，可在原画面中核对。")
                self.truncated+=1
                continue
            f=max(feet,key=lambda item:self.markers[item]['votes'])
            if len(feet)>1 and any(self.markers[t]['votes']>1 for t in feet if t!=f):
                self.warnings.append("出现无法一一配对的时间栏，已单独提示。")
            if self.markers[f]['group']=='earlier':continue
            selected.append((max(0,a-20),a,f,end))
        used={p[2] for p in selected}
        missing=[y for y in self.markers if y<cut and y not in used and self.markers[y]['votes']>=2]
        if missing:self.warnings.append(f"有 {len(missing)} 个时间栏未与头像配对，请核对原画面。")
        if not selected and self.boundary is None:raise Issue("未找到可配对的动态和时间。请打开朋友圈顶部，使用推荐布局，或改用本地资料导入。")
        return selected,cut

def acquire(driver,track,limit=200,refresh=False,back=False):
    if not 1<=limit<=1000:raise Issue("屏数上限应为 1 至 1000。")
    base=driver.locate_top(recover=True)
    track.info=driver.info()
    track.emit(f"已确认朋友圈　·　{track.info['theme']}　·　{track.info['dpi']} DPI")
    if refresh:
        track.emit("已核对顶部，正在请求刷新…")
        base=driver.refresh()
        track.refreshed=True
        track.info=driver.info()
    result=track.put(base,now())
    for n in range(1,limit):
        if result=='end':break
        check_cancel(track.stop)
        try:
            driver.turn()
            track.moves+=1
            snap=driver.read()
            result=track.put(snap,now())
            if result in ('gap','static'):
                driver.wait(.8)
                result=track.put(driver.read(),now())
            if result=='gap':
                track.reason="画面不能连续拼接，已停在最后确认位置。"
                break
            if result=='static':
                track.reason="画面未继续移动，未确认跨日。"
                break
        except InterruptedError:raise
        except Exception as e:
            track.reason=str(e) if isinstance(e,RuntimeError) else '窗口状态改变，已中止读取。'
            track.safety=1
            break
    else:
        if result!='end':track.reason=f"达到本轮 {limit} 屏上限，尚未确认跨日。"
    if back and track.moves and not track.safety and result not in ('gap','static'):
        track.emit("正在返回原封面…")
        try:driver.restore_top(track.moves+2)
        except InterruptedError:raise
        except Exception:
            track.safety=1
            track.warnings.append("未确认回到封面，已取消后续刷新。")
    return track

def replay(track,path,*,expected=None):
    """Read existing local, cropped evidence only. Never load untrusted Python or executables."""
    source=Path(path).resolve()
    index=read(source/'原画面索引.json')
    if not isinstance(index,list) or not 1<=len(index)<=1000:raise Issue("原画面索引无效。")
    profile=read(source/'采集信息.json') if (source/'采集信息.json').is_file() else {}
    height=profile.get('height',0)
    track.info=profile.get('screen',{})
    track.reason="按已存画面的范围回放。"
    track.source="回放"
    for i,p in enumerate(index):
        track.check()
        src=safe_rel(source,p["src"])
        if src.suffix.lower()!='.png' or digest(src)!=p["sha256"]:raise Issue("原画面校验失败或文件已变化。")
        with Image.open(src) as im:
            if im.width>2200 or im.height>8000:raise Issue("回放图像尺寸超限。")
            raw=im.convert("RGB")
        if not height:height=raw.height
        if not 160<=height<8000:raise Issue("回放原画面高度不正确。")
        size=p['end']-p['top']
        if not 0<size<=height:raise Issue("原画面索引高度异常。")
        if size<height:
            full=Image.new('RGB',(raw.width,round(raw.height*height/size)),tuple(track.info.get('background',(30,30,31))))
            full.paste(raw)
            raw=full
        at=dt.datetime.fromisoformat(p['at'])
        normal=v.standardize(raw,height,track.info.get('background'))
        state=track.put(Screen(raw,normal),at)
        if state=='gap' or (state=='static' and i>0):raise Issue("回放画面重叠不足或顺序异常。")
        if abs(track.frames[-1]['pos']-p['top'])>max(4,len(track.frames)//3):raise Issue("回放偏移与原始记录不一致。")
        if state=='end':break
    track.replay_cut=index[-1]['end']
    return track

