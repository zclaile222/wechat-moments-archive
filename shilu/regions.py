"""Offline horizontal text detection for photographs, link cards and discussion areas."""
import re
import numpy as np
from PIL import Image,ImageOps
from .lines import session,decode,key


def components(prob,threshold=.35):
    """Join nearby foreground runs on successive scanlines, without OpenCV."""
    mask=prob>threshold
    yy,xx=np.nonzero(np.diff(np.pad(mask,((0,0),(1,1))),axis=1))
    prev=[];active=[];runs=[];roots=[]
    def root(i):
        while roots[i]!=i:
            roots[i]=roots[roots[i]]
            i=roots[i]
        return i
    last=-2
    for y,x,x2 in zip(yy[::2].tolist(),xx[::2].tolist(),xx[1::2].tolist()):
        if y!=last:
            prev=active if last+1==y else []
            active=[]
            last=y
        j=len(runs);roots.append(j)
        for a,b,p in prev:
            if b<x:continue
            if a>x2:break
            roots[root(p)]=root(j)
        runs.append((x,x2,y));active.append((x,x2,j))
    stats={}
    for j,(x,x2,y) in enumerate(runs):
        r=stats.setdefault(root(j),[x,y,x2,y+1,0,0.])
        r[0]=min(r[0],x);r[2]=max(r[2],x2);r[3]=y+1
        r[4]+=x2-x;r[5]+=float(prob[y,x:x2].sum())
    for x,y,x2,y2,n,total in stats.values():
        if n>=12 and n>=.18*(x2-x)*(y2-y) and total/n>=.62:
            yield x,y,x2,y2


def text_boxes(im):
    """Coordinates in original pixels. Upscaling locates text but adds no detail."""
    if min(im.size)<8:return []
    scale=min(2.,960/max(im.size))
    width,height=[max(32,round(d*scale/32)*32) for d in im.size]
    pixels=np.asarray(im.convert('RGB').resize((width,height),Image.Resampling.BILINEAR),np.float32)
    tensor=(pixels[:,:,::-1].transpose(2,0,1)[None]/127.5-1.0)
    prob=session('det').run(None,{'x':tensor})[0][0,0]
    sx=im.width/prob.shape[1];sy=im.height/prob.shape[0]
    boxes=[]
    for left,top,right,bottom in components(prob):
        h=(bottom-top)*sy
        if h<4.2 or (right-left)*sx<max(9,h):continue
        pad=max(2.5,h*.63)
        x0=max(0,round(left*sx-pad));x1=min(im.width,round(right*sx+pad))
        y0=max(0,round(top*sy-pad*.9));y1=min(im.height,round(bottom*sy+pad*.9))
        if y1-y0>=10:boxes.append((x0,y0,x1,y1))
    return sorted(boxes,key=lambda p:(round((p[1]+p[3])/12),p[0]))


def read_region(im,*,ui=False,limit=18):
    """Conservatively export only readable regions. Keep source pixels separately."""
    if im is None or min(im.size)<8:return ''
    # Prioritize large print over barely legible rows in busy thumbnails.
    boxes=text_boxes(im)
    boxes=sorted(sorted(boxes,key=lambda q:q[3]-q[1],reverse=True)[:limit],
                 key=lambda q:(round((q[1]+q[3])/12),q[0]))
    results=[]
    for x,y,right,bottom in boxes:
        patch=im.crop((x,y,right,bottom))
        if not ui and patch.height<12:continue
        bg=patch.getpixel((0,0))
        patch=ImageOps.expand(patch,2,fill=bg)
        a=decode(patch)
        b=decode(patch,True)
        word,mean,low=max((a,b),key=lambda p:p[1]+p[2]*.08)
        agree=key(a[0])==key(b[0])
        if not word or not re.search(r'[\w\u3400-\u9fff]',word):continue
        if ui:
            if mean<.80 or (not agree and (mean<.92 or low<.32)):continue
        else:
            if len(key(word))<2 or mean<.79:continue
            # Small print needs support from a separate model. Never repair
            # missing text with a language-model guess or the nearest caption.
            match=None
            for light in (False,True):
                other=decode(patch,light,'server')
                if other[1]<.85 or other[2]<.26:continue
                candidates=[p for p in (a,b) if key(p[0])==key(other[0]) and p[1]>=.79]
                if not candidates:continue
                primary=max(candidates,key=lambda p:p[1])
                if max(primary[1],other[1])<.93 and (len(key(primary[0]))<4 or not agree):continue
                if len(key(primary[0]))<2:continue
                match=primary[0]
                break
            if match is None:continue
            word=match
        results.append((x,(y+bottom)/2,bottom-y,word))
    # Join words on the same baseline. Do not invent punctuation between regions.
    rows=[]
    for x,cy,h,word in results:
        if rows and abs(rows[-1][0]-cy)<.42*min(rows[-1][1],h):
            rows[-1][2].append((x,word))
        else:rows.append((cy,h,[(x,word)]))
    return '\n'.join(' '.join(word for _,word in sorted(row)) for _,_,row in rows)

