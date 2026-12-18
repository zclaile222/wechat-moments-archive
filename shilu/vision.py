"""Local pixel geometry, timestamp recognition and evidence segmentation at 120 logical DPI."""
from collections import Counter
import datetime as dt
import io
import re
import unicodedata
import numpy as np
from PIL import Image, ImageOps
from .lines import recognize_line

WIDTH=696
BG=np.array([30,30,31],dtype='int16')
def has_windows_ocr():
    try:
        import media
        return media.engine() is not None
    except Exception:return False

async def ocr_rects(im,factor=2):
    import media
    try:ocr=media.engine()
    except Exception:return []
    from winrt.windows.storage.streams import InMemoryRandomAccessStream, DataWriter
    from winrt.windows.graphics.imaging import BitmapDecoder
    buf=io.BytesIO()
    im.convert("RGB").resize((im.width*factor,im.height*factor)).save(buf,format="PNG")
    with InMemoryRandomAccessStream() as stream:
        writer=DataWriter(stream)
        writer.write_bytes(buf.getvalue())
        await writer.store_async()
        writer.detach_stream()
        stream.seek(0)
        decoder=await BitmapDecoder.create_async(stream)
        with await decoder.get_software_bitmap_async() as bitmap:
            result=await ocr.recognize_async(bitmap)
            rows=[]
            for line in result.lines:
                rects=[word.bounding_rect for word in line.words]
                if not rects:continue
                pos=(round(min(r.x for r in rects)/factor),round(min(r.y for r in rects)/factor),
                    round(max(r.x+r.width for r in rects)/factor),round(max(r.y+r.height for r in rects)/factor))
                content=re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])","",line.text).strip()
                rows.append((*pos,content))
            return rows

def ranges(m):
    return [tuple(map(int,p)) for p in np.flatnonzero(np.diff(np.r_[0,m.astype(int),0])).reshape(-1,2)]


def background(im):
    a=np.asarray(im)
    border=np.concatenate((a[:,:17],a[:,-13:]),axis=1)
    pix=border[::2,::3].reshape(-1,3)
    vals,count=np.unique(pix,axis=0,return_counts=True)
    return vals[count.argmax()]

def standardize(raw,height,bg=None):
    """Normalize only the working copy. Evidence is stored at its original resolution."""
    im=raw.convert('RGB')
    if im.size!=(WIDTH,height):im=im.resize((WIDTH,height),Image.Resampling.LANCZOS)
    bg=np.asarray(bg if bg is not None else background(im)).astype('int16')
    if np.array_equal(bg,BG):return im
    a=np.asarray(im).astype('int16')
    if bg.mean()>140:
        # Retain colour in the original. On the analysis copy invert light UI contrast.
        a=255-a
        bg=255-bg
    flat=(abs(a-bg)<=4).all(axis=2)
    a[flat]=BG
    return Image.fromarray(np.clip(a,0,255).astype('uint8'))

def avatars(im):
    a=np.asarray(im).astype('int16')
    m=(abs(a[:,31:79]-BG)>8).any(axis=2).sum(axis=1)>11
    return [u for u,v in ranges(m) if 46<=v-u<=54]

def footer_y(im):
    # The ellipsis button sits opposite the timestamp. Require its height, contrast and two dots.
    a=np.asarray(im).astype('int16')
    side=a[:,632:668]
    visible=(abs(side-BG)>6).any(axis=2)
    lines=(visible.sum(axis=1)>=22)
    starts=avatars(im)
    out=[]
    for u,v in ranges(lines):
        y=(u+v)//2
        if not (21<=v-u<=29 and 16<=y<im.height-16):continue
        if any(-5<=y-a<46 for a in starts):continue
        strip=a[y-3:y+4,634:666]
        if np.max(np.ptp(strip,axis=1))<30:continue
        if (abs(a[y-10:y+11,94:157]-BG)>13).any(axis=2).sum()<11:continue
        out.append(y)
    return out

def dividers(im):
    # Horizontal separators are a fallback when an avatar has a nearly uniform background.
    a=np.asarray(im).astype('int16')
    m=(np.ptp(a[:,45:659],axis=1).max(axis=1)<=4)&(abs(a[:,80]-BG).max(axis=1)>5)
    return [u for u,v in ranges(m) if v-u<=3 and u>5]

RX=re.compile(r'^(刚刚|刚才|今天|昨天|昨日|前天|\d{1,3}(?:个?小时|分钟|秒|天)前|(?:\d{4}年)?\d{1,2}月\d{1,2}日)')
def stamp(t):
    s=re.sub(r'\s','',unicodedata.normalize('NFKC',t))
    m=RX.match(s)
    return m[0] if m else ''
def bucket(s,at):
    if s in ('昨天','昨日','前天') or re.fullmatch(r'[1-9]\d*天前',s):return 'earlier'
    if s in ('今天','刚刚','刚才'):return 'today'
    if '月' in s:
        nums=list(map(int,re.findall(r'\d+',s)))
        try:
            v=dt.date(nums[0] if len(nums)==3 else at.year,*nums[-2:])
            return 'today' if v==at.date() else 'earlier'
        except (ValueError,IndexError):return 'unknown'
    if not s:return 'unknown'
    n=int(re.match('[0-9]+',s)[0])
    unit=3600 if '小时' in s else 60 if '分钟' in s else 1
    sec=at.hour*3600+at.minute*60+at.second
    return 'today' if (n+1)*unit<=sec else 'earlier' if n*unit>sec else 'boundary'


def align(before,after):
    """Estimate vertical shift using the full strip and independent stationary margins.
    Return None if content cannot be joined with evidence. Never extrapolate a missing page.
    """
    if before.size!=after.size or before.width!=WIDTH:return None
    h=before.height
    if h<160:return None
    u=np.asarray(before).astype('int16')
    v=np.asarray(after).astype('int16')
    x=np.asarray(before.convert('L').resize((68,h))).astype('int16')
    y=np.asarray(after.convert('L').resize((68,h))).astype('int16')
    def cost(i):
        diff=abs(x[i:h-5:5]-y[:h-i-5:5])
        return float((diff>13).mean()+np.minimum(diff,10).mean()/50)
    span=max(110,round(h*.205))
    shifts=range(0,h-span+1)
    candidates=sorted((cost(i),i) for i in shifts)
    score,k=candidates[0]
    if score<.0004 and k==0:return (0,score)
    anchors=Counter()
    for lookup in (avatars,footer_y,dividers):
        a=lookup(before)
        b=lookup(after)
        for left in a:
            for right in b:
                i=left-right
                if 0<=i<=h-span:anchors[i]+=1
    for j in sorted(set(anchors)|{k},key=lambda j:(cost(j)-.015*min(anchors[j],3),j)):
        s=cost(j)
        diff=abs(u[j:h-3]-v[:h-j-3])
        # Evidence in both the content and the outer margins prevents accepting a blank match.
        margins=np.concatenate((diff[:,:83],diff[:,621:]),axis=1)
        detail=(abs(u[j:h-3]-BG)>12).any(axis=2).mean()
        if detail<.001:continue
        if s<=.008 and (detail>.009 or anchors[j]):return j,s
        if anchors[j] and (margins>15).mean()<.012 and (s<.33 or anchors[j]>1):return j,s
        alt=next((e for e,i in candidates if abs(i-j)>6),1)
        if j==k and s<.092 and alt>s+.008 and (margins>15).mean()<.045:return j,s
    return None

def cleaned(s):
    s=re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[，。、！？）」：；\u3400-\u9fff])','',s)
    s=re.sub(r'(?<=[，。、！？「（：；])\s+(?=[\u3400-\u9fff])','',s)
    return s.strip()
async def text(im,scale=2,contrast=False):
    if min(im.size)<3:return ''
    if contrast:im=ImageOps.invert(ImageOps.autocontrast(im.convert('L')))
    rows=await ocr_rects(im,min(scale,max(1,3400//max(im.size))))
    return "\n".join(cleaned(r[-1]) for r in sorted(rows,key=lambda r:(r[1],r[0])) if r[-1].strip())

async def clock_read(im,y,at):
    votes=[]
    for i in (2,3,4):
        s=stamp(await text(im.crop((88,y-16,209,y+17)),i,i==4))
        if s:votes.append(s)
    rec,conf,same=recognize_line(im.crop((0,y-12,WIDTH,y+14)),90,160)
    val=stamp(rec)
    if val and conf>.85:
        votes.extend([val]*(2 if same else 1))
    if not votes:return '',0,'unknown'
    ranked=Counter(votes).most_common()
    label,count=ranked[0]
    if len(ranked)>1 and ranked[1][1]==count:return label,1,'unknown'
    return label,count,bucket(label,at) if count>=2 else 'unknown'

OCR_REVISION=4

def layout(im,top,foot):
    """Return caption rows and media rectangles in the same coordinate system.
    Look for solid panels even when their colour differs from the UI by only a
    few levels. Never send a multiline region to the single-line recognizer.
    """
    a=np.asarray(im,dtype='int16')[:,95:670]
    diff=abs(a-BG).max(2)
    mask=diff>1
    dense=mask.sum(1)
    begin=max(0,top+28)
    end=min(im.height,foot-14)
    rows=[];media=[];unresolved=False
    if begin>=end:return rows,media,False
    for first,last in ranges(dense[begin:end]>0):
        u=first+begin;v=last+begin
        if v-u<=3:continue
        if v-u>=32:
            # Media and link cards present a broad, nearly continuous surface.
            # Split grid columns independently, based on their occupied height.
            cols=mask[u:v].mean(0)>.45
            spans=[(x1,x2) for x1,x2 in ranges(cols) if x2-x1>=72]
            if spans and v-u>=57 and (dense[u:v]>64).mean()>.70:
                for x1,x2 in spans:
                    media.append((95+x1,u,95+x2,v))
                continue
            if media:continue
            # Touching glyphs across adjacent text lines can form a tall band.
            # Only split it if genuine dark gutters exist between rows.
            ink=(diff[u:v]>36).sum(1)
            parts=[(u+x,u+y) for x,y in ranges(ink>3) if y-x>3]
            if len(parts)>1 and all(y-x<=27 for x,y in parts):
                rows.extend(parts)
            else:unresolved=True
            continue
        if media:continue
        if rows and u-rows[-1][1]<=3 and v-rows[-1][0]<=27:
            rows[-1]=(rows[-1][0],v)
        else:rows.append((u,v))
    return rows,media,unresolved

def tiles(im,y,top=20):
    return [(*b,im.crop(b)) for b in layout(im,top,y)[1]]

def read_content(im,top,foot,raw=None,check=lambda:None):
    from .lines import read_ui
    from .regions import read_region
    raw=im if raw is None else raw
    who,nick_unclear,nick_icon=read_ui(im.crop((88,max(0,top-1),679,top+28)),name=True)
    rows,locations,unresolved=layout(im,top,foot)
    texts=[];visible=[];folded=False;emoji=False;uncertain=unresolved
    for u,v in rows:
        check()
        strip=im.crop((88,u,679,v))
        word,weak,icons=read_ui(strip)
        if word.replace(' ','')=='全文' and (u,v)==rows[-1] and len(rows)>1:
            # A real post can also contain the word 全文. Only strip the blue UI control.
            colors=np.asarray(strip,dtype='int16')
            if ((colors[:,:,2]-colors[:,:,0])>22).sum()>26:
                folded=True
                continue
        visible.append((u,v))
        emoji|=icons
        uncertain|=weak
        if word:texts.append(cleaned(word))
    body='\n'.join(texts)
    expected=bool(visible or unresolved)
    caption=[]
    if visible:
        caption=[88,max(0,visible[0][0]-5),679,min(foot-14,visible[-1][1]+5)]
    picture_text=[]
    for bounds in locations:
        check()
        part=read_region(raw.crop(bounds))
        if part:picture_text.append(part)
    extra=''
    if locations:
        after=max(r[3] for r in locations)+1
        if after+8<foot-14:
            extra=read_region(raw.crop((87,after,678,foot-14)),ui=True)
    check()
    bottom=max(foot+18,im.height-4)
    fill=(abs(np.asarray(im,dtype='int16')[foot+18:bottom,95:670]-BG)>5).any(2)
    reacted=bool((fill.sum(axis=1)>350).sum()>14)
    comments=read_region(raw.crop((93,foot+18,679,bottom)),ui=True,limit=50) if reacted else ''
    flags=[]
    if not who or nick_unclear:flags.append('显示名待核')
    if nick_icon:flags.append('昵称含图形')
    if not body:flags.append('仅表情或图形' if emoji and not uncertain else '正文待核' if expected else '无可见配文')
    if emoji and body:flags.append('表情见配文原图')
    if uncertain and body:flags.append('文字待核')
    if folded:flags.append('有折叠文字')
    if reacted and not comments:flags.append('互动请看原画面')
    return dict(person=who,body=body,media=bool(locations),mediaText='\n'.join(picture_text),
                extra=extra,reactions=reacted,interaction=comments,folded=folded,flags=flags,
                expected=expected,photoBands=len(set(r[1] for r in locations)),emoji=emoji,
                captionBox=caption,ocrRevision=OCR_REVISION)

async def parse_card(im,top,foot,at,*,raw=None,check=lambda:None):
    label,votes,when=await clock_read(im,foot,at)
    content=read_content(im,top,foot,raw,check)
    if when!='today':content['flags'].append('时间待核' if when=='unknown' else '跨日时间待核')
    return dict(**content,shown=label,timeVotes=votes,group=when)

def video_check(pic):
    w,h=pic.size
    if min(pic.size)<110:return 0,0,0
    ox,oy=w//2,h//2
    p=np.asarray(pic.crop((ox-30,oy-30,ox+31,oy+31)))
    y,x=np.indices(p.shape[:2])
    high=np.min(p,axis=2)>235
    bright=np.min(p,axis=2)>205
    best=-1
    for u in range(28,33):
        for v in range(28,33):
            yy,xx=y-v,x-u
            rad=np.hypot(xx,yy)
            ring=(rad>23.6)&(rad<=25.6)
            triangle=(xx>=-5)&(xx<=8)&(abs(yy)<=.53*(9-xx))
            others=(rad<22)&~((xx>=-8)&(xx<=12)&(abs(yy)<=.65*(13-xx)))
            ring_score=bright[ring].mean()
            play_score=high[triangle].mean()
            surrounding=high[others].mean()
            score=ring_score+play_score-surrounding*1.5
            if score>best:result=(ring_score,play_score,surrounding);best=score
    return tuple(round(float(f),2) for f in result)

