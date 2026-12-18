"""Preserve the visible strip once, with per-entry visual evidence and links to native pixels."""
import asyncio
from functools import lru_cache
import hashlib
import numpy as np
from PIL import Image
from . import vision as v
from .files import Issue,save,child,digest
from briefing.topics import Matcher

def visual_hash(img):
    a=np.asarray(img.convert('L').resize((12,12)))
    return np.packbits(a>np.median(a)).tobytes().hex()

def raw_digest(im):
    return hashlib.sha256(im.tobytes()).hexdigest()

def spans(entries):
    return sorted(set(int(r['page']) for r in entries))

class Original:
    def __init__(self,track):
        self.src=track
        self.height=track.height
        self.frames=track.frames
        self.bg=track.info.get('background')
        self.view=lru_cache(5)(self._view)

    def _view(self,i):
        r=self.frames[i]
        with Image.open(self.src.stage/r["file"]) as im:
            raw=im.convert('RGB')
        if raw.size!=(v.WIDTH,self.height):raw=raw.resize((v.WIDTH,self.height),Image.Resampling.LANCZOS)
        return raw

    def segment(self,u,b):
        full=Image.new("RGB",(v.WIDTH,b-u))
        used=[]
        y=u
        while y<b:
            opts=[i for i,r in enumerate(self.frames) if r['pos']<=y<r['pos']+self.height]
            if not opts:raise Issue("拼接中存在缺失画面。")
            def margin(i):
                t=self.frames[i]['pos']
                return min(y-t,t+self.height-b)
            best=max(opts,key=margin)
            top=self.frames[best]['pos']
            end=min(top+self.height,b)
            if end<b and best+1<len(self.frames):
                # Prefer a line without discontinuities through a moving thumbnail.
                other=self.frames[best+1]['pos']
                start=max(other+3,y+12)
                if end>start+8:
                    p=np.asarray(self.view(best))[start-top:end-top]
                    q=np.asarray(self.view(best+1))[start-other:end-other]
                    diff=abs(p.astype('int16')-q).mean(axis=(1,2))
                    cost=diff+np.std(p,axis=(1,2))*.05
                    end=start+int(np.argmin(cost[2:-2]))+2
            if end<=y:raise Issue("原画面无法拼接，已保留上一份结果。")
            full.paste(self.view(best).crop((0,y-top,v.WIDTH,end-top)),(0,y-u))
            used.append(best+1)
            y=end
        return full,used

    def save_frames(self,out,cut):
        dest=child(out,'原画面')
        pages=[]
        for i,r in enumerate(self.frames):
            self.src.check()
            y=r['pos']
            end=min(cut,y+self.height)
            if end<=y or (pages and pages[-1]['end']>=end):break
            f=dest/f"{i+1:04}.png"
            with Image.open(self.src.stage/r['file']) as img:
                native=min(img.height,round((end-y)*img.height/self.height))
                if native<=0:break
                img.crop((0,0,img.width,native)).save(f,compress_level=3)
            pages.append(dict(page=i+1,top=y,end=end,at=r["at"],src=f.relative_to(out).as_posix(),sha256=digest(f)))
        save(out/'原画面索引.json',pages)
        return pages

    def movement(self,bounds,base):
        x,t,x2,bottom,pic=bounds
        page_nums=[]
        for i,r in enumerate(self.frames):
            start=r['pos']
            a,b=max(base+t,start),min(base+bottom,start+self.height)
            if b-a<60:continue
            seen=self.view(i).crop((x,a-start,x2,b-start))
            diff=abs(np.asarray(seen).astype('int16')-np.asarray(pic.crop((0,a-base-t,x2-x,b-base-t))))
            if (diff>15).any(axis=2).mean()>.15:page_nums.append(i+1)
        return page_nums

async def compile_evidence(track,out,topics,*,run_id):
    selected,cut=track.pairs()
    track.check()
    track.emit('正在核对跨屏位置与原画面…')
    src=Original(track)
    pages=src.save_frames(out,cut)
    # An earlier day's tail can occupy an unsaved page. Use retained pages only.
    src.frames=src.frames[:len(pages)]
    model=Matcher(topics)
    cards=child(out,'逐条画面')
    media=child(out,'媒体预览')
    records=[]
    try:
        for i,(u,a,f,b) in enumerate(selected,1):
            track.check()
            track.emit(f"正在识别配文、图片和可见互动　{i} / {len(selected)}")
            raw,used=src.segment(u,b)
            im=v.standardize(raw,raw.height,src.bg)
            label=track.markers[f]
            at=v.dt.datetime.fromisoformat(label['at'])
            rec=await v.parse_card(im,a-u,f-u,at,raw=raw,check=track.check)
            # Trust the best full-frame timestamp reading, never a newer capture time.
            if label['votes']>=2:
                rec.update(shown=label["label"],timeVotes=label['votes'],group=label['group'])
                if label['group']=='today':
                    rec["flags"]=[k for k in rec["flags"] if k not in ('时间待核','跨日时间待核')]
            if rec['group']=='earlier':
                track.warnings.append('一条补判为更早日期的内容未列入统计。')
                continue
            if rec['group']!='today' and not any('时间待核' in f for f in rec['flags']):rec['flags'].append('时间待核')
            dest=cards/f'{i:04}.png'
            raw.save(dest,compress_level=3)
            analysis=model.analyze(rec['body'])
            if analysis.flags and analysis.flags!='无可分类文字':rec['flags'].append(analysis.flags)
            items=v.tiles(im,f-u,a-u)
            previews=[]
            for k,(xx,yy,x2,y2,_) in enumerate(items,1):
                tile=raw.crop((xx,yy,x2,y2))
                name=media/f'{i:04}-{k:02}.png'
                tile.save(name,compress_level=3)
                previews.append(dict(src=name.relative_to(out).as_posix(),sha256=digest(name),hash=visual_hash(tile)))
            video=''
            changed=[]
            if len(items)==1:
                x,y,w,h,_=items[0]
                pic=raw.crop((x,y,w,h))
                ring,play,bg=v.video_check(pic)
                if ring>=.35 and play>=.94 and bg<.08:video='播放图标'
                elif min(pic.size)>150:
                    changed=[n for n in src.movement((x,y,w,h,pic),u) if n<=len(pages)]
                    if changed:video='画面有变化'
            avatar=raw.crop((30,a-u,80,a-u+50))
            rec.update(id=i,at=label['at'],src=dest.relative_to(out).as_posix(),pages=used,top=u,end=b,foot=f,avatarTop=a-u,
                       hash=digest(dest),topic=analysis.topic,method=analysis.method,excerpt=analysis.excerpt,
                       clockScreen=label['screen'],motionPages=changed,videoHint=video,previews=previews,
                       avatar=visual_hash(avatar),avatarHash=raw_digest(avatar),run=run_id,
                       textLines=len(rec['body'].splitlines()))
            records.append(rec)
    finally:src.view.cache_clear()
    if not v.has_windows_ocr():track.warnings.append("系统中文 OCR 未启用，时间仅使用本地模型识别。")
    if track.source=='现场' and not track.boundary:track.warnings.append('未确认跨日位置，本轮属于部分采集。')
    info=dict(run=run_id,day=track.day.isoformat(),height=track.height,screen=track.info,
              start=track.frames[0]['at'],finish=track.frames[-1]['at'],screens=len(track.frames),
              complete=bool(track.boundary is not None and not track.truncated and not track.safety and not track.warnings),
              source=track.source,reason=track.reason,refreshed=track.refreshed,
              warnings=list(dict.fromkeys(track.warnings)),model=model.mode,
              boundary=track.markers[track.boundary]['label'] if track.boundary else '',
              status='已至跨日位置' if track.boundary else '回放已完成' if track.source=='回放' else '未确认跨日',
              pages=len(pages),count=len(records))
    save(out/'采集信息.json',info)
    save(out/'逐条识别.json',records)
    return info,pages,records

