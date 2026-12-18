"""Read individual lines locally. Input is a cropped dark-mode text row with no avatar."""
from pathlib import Path
from collections import Counter
import re, unicodedata
from functools import lru_cache
import hashlib
import numpy as np
from PIL import Image,ImageOps
import onnxruntime as ort

MODELS={
    'mobile': ('ch_PP-OCRv5_rec_mobile.onnx','5825fc7ebf84ae7a412be049820b4d86d77620f204a041697b0494669b1742c5'),
    'server': ('ch_PP-OCRv5_rec_server.onnx','e09385400eaaaef34ceff54aeb7c4f0f1fe014c27fa8b9905d4709b65746562a'),
    'det': ('ch_PP-OCRv5_det_mobile.onnx','4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae')
}

@lru_cache(3)
def session(kind):
    name,expected=MODELS[kind]
    model=Path(__file__).parent/'models'/name
    with model.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=expected:
            raise RuntimeError("识别模型校验未通过")
    ort.disable_telemetry_events()
    options=ort.SessionOptions()
    # Very small convolution weights can trigger slow subnormal arithmetic on
    # x86. Set this for the first session and every inference worker pool.
    options.add_session_config_entry("session.set_denormal_as_zero","1")
    options.intra_op_num_threads=3
    options.inter_op_num_threads=1
    return ort.InferenceSession(str(model),sess_options=options,providers=['CPUExecutionProvider'])

@lru_cache(2)
def load_recognizer(kind="mobile"):
    model=session(kind)
    vocab=['']+model.get_modelmeta().custom_metadata_map['character'].splitlines()+[' ']
    assert len(vocab)==model.get_outputs()[0].shape[-1]
    return model,vocab

def decode(im,light=False,kind="mobile"):
    model,vocab=load_recognizer(kind)
    if light:im=ImageOps.invert(ImageOps.autocontrast(im.convert('L'))).convert('RGB')
    w=min(2048,max(8,(im.width*48+im.height-1)//im.height))
    img=np.asarray(im.resize((w,48),Image.Resampling.BILINEAR),dtype=np.float32)
    batch=np.zeros((1,3,48,max(w,320)),dtype=np.float32)
    batch[0,:,:,:w]=img[:,:,::-1].transpose((2,0,1))/127.5-1
    out=model.run(None,{'x':batch})[0][0]
    values=out.argmax(axis=1)
    keep=(values!=0)&np.r_[True,values[1:]!=values[:-1]]
    word=''.join(vocab[i] for i in values[keep]).strip()
    conf=out.max(axis=1)[keep]
    if not word or not len(conf):return '',0.,0.
    return word,round(float(conf.mean()),4),round(float(conf.min()),4)

def read_line(im,light=False):
    return decode(im,light)[:2]

def tight(im,x0=88,x1=679,margin=4):
    arr=np.asarray(im).astype('int16')[:,x0:x1]
    visible=(abs(arr-[30,30,31])>23).any(axis=2)
    yy,xx=np.nonzero(visible)
    if not len(xx):return None
    l,r,t,b=x0+int(xx.min()),x0+int(xx.max())+1,int(yy.min()),int(yy.max())+1
    rect=im.crop((l,t,r,b))
    return ImageOps.expand(rect,(margin,margin),fill=(30,30,31))
def recognize_line(im,x0=88,x1=679):
    crop=tight(im,x0,x1)
    if crop is None:return '',0,False
    first=read_line(crop,False)
    second=read_line(crop,True)
    word,conf=max((first,second),key=lambda x:x[1])
    return word,conf,first[0]==second[0]

def key(s):
    return ''.join(unicodedata.normalize('NFKC',s).split())

def trailing_dots(pixels):
    """Identify a run of equally spaced baseline dots before CTC collapses repeats."""
    mask=(abs(pixels.astype('int16')-[30,30,31])>23).any(2)
    spans=np.flatnonzero(np.diff(np.r_[0,mask.any(0).astype(int),0])).reshape(-1,2)
    dots=[]
    for x,x2 in spans[::-1]:
        y=np.where(mask[:,x:x2])[0]
        if x2-x>4 or y.max()-y.min()>3 or y.min()<len(pixels)*.55:break
        if dots and not 3<=dots[-1]-x<=7:break
        dots.append(x)
    if len(dots)<3 or len(dots)==len(spans) or np.ptp(np.diff(dots))>2:return 0,None
    return len(dots),dots[-1]

def restore_spaces(word,pixels):
    """Recover dropped spaces at script transitions using visible blank columns.
    Add a space only if a separate reading of an adjacent run agrees after normalization
    with the corresponding end of the full line. Never modify recognized characters.
    """
    transitions=[m.start() for m in re.finditer(
        r'(?<=[\u3400-\u9fff])(?=[A-Za-z0-9])|(?<=[A-Za-z0-9])(?=[\u3400-\u9fff])',word)]
    if not transitions:return word
    fg=(abs(pixels.astype('int16')-[30,30,31])>24).any(2)
    cols=np.flatnonzero(fg.any(0))
    if not len(cols):return word
    gaps=[(int(a),int(b)) for a,b in zip(cols,cols[1:]) if 5<=b-a-1<=14]
    if not gaps or len(gaps)>14:return word
    # Bound work on long mixed-language lines and skip punctuation gaps.
    pos=np.cumsum([0]+[1. if ord(c)>255 else .3 if c==' ' else .56 for c in word])
    source=Image.fromarray(pixels)
    found=set()
    for a,b in gaps:
        frac=((a+b)/2-cols[0])/(cols[-1]-cols[0]+1)
        options=[i for i in transitions if i not in found and abs(pos[i]/pos[-1]-frac)<.115]
        if not options:continue
        for left in (frac<=.5,frac>.5):
            part=tight(source,0,a+1) if left else tight(source,b,source.width)
            if part is None:continue
            value,score=read_line(part)
            if not value or score<.90:continue
            matches=[i for i in options if key(word[:i] if left else word[i:])==key(value)]
            if len(matches)==1:
                found.add(matches[0])
                break
    for i in sorted(found,reverse=True):word=word[:i]+' '+word[i:]
    return word

def read_ui(strip,*,name=False):
    """Read one UI line only. Remove separate right-hand labels and colour emoji.
    Never flatten an entire picture into an OCR row.
    """
    if not 2<=strip.height<=32:return '',True,False
    pixels=np.array(strip.convert('RGB'))
    delta=abs(pixels.astype('int16')-np.array([30,30,31]))
    cols=np.flatnonzero((delta>23).any(axis=(0,2)))
    if not len(cols):return '',False,False
    if name:
        # A right-aligned control is separated by a large horizontal gap.
        split=np.flatnonzero((np.diff(cols)>42)&(cols[1:]>strip.width*.70))
        if len(split):pixels[:,cols[split[0]+1]:]=(30,30,31)
    # WeChat's blue name/link text has moderate chroma. Mask compact, vivid
    # clusters only, leaving the exact symbols in the adjacent original crop.
    chroma=np.ptp(pixels,axis=2)>(85 if name else 67)
    saturated=np.flatnonzero(chroma.sum(0)>=2)
    emoji=False
    for run in np.split(saturated,np.flatnonzero(np.diff(saturated)>4)+1):
        if len(run)<5 or run[-1]-run[0]>110:continue
        x0=max(0,int(run[0])-2)
        x1=min(strip.width,int(run[-1])+3)
        if chroma[:,x0:x1].sum()<44:continue
        emoji=True
        pixels[:,x0:x1]=(30,30,31)
    ink=(abs(pixels.astype('int16')-[30,30,31])>28).any(2)
    if emoji:
        c=np.flatnonzero(ink.any(0))
        for cluster in np.split(c,np.flatnonzero(np.diff(c)>3)+1):
            if len(cluster) and len(cluster)<=2 and ink[:,cluster].sum()<10:pixels[:,cluster]=(30,30,31)
        if ink.sum()<15:return '',False,True
    dots,start=trailing_dots(pixels)
    if dots:pixels[:,start:]=(30,30,31)
    im=tight(Image.fromarray(pixels),0,strip.width)
    if im is None:return '',False,emoji
    original=decode(im)
    inverse=decode(im,True)
    choices=[original,inverse]
    same=key(original[0])==key(inverse[0])
    best=max(choices,key=lambda v:v[1]+.08*v[2])
    if not same or best[1]<.975 or min(original[2],inverse[2])<.85 or len(best[0])>=12:
        # A larger independent recognizer resolves difficult cases. Easy rows
        # stay on the faster model, which retains English word boundaries well.
        stronger=decode(im,False,'server')
        choices.append(stronger)
        if (stronger[1]>.90 and key(stronger[0]) not in {key(original[0]),key(inverse[0])}):
            # Two renderings of the same model can share a mistaken glyph. A new
            # margin changes the sampling phase and can break that tie.
            shifted=ImageOps.expand(im,1,fill=(30,30,31))
            choices.extend((decode(shifted),decode(shifted,True)))
        votes=Counter(key(t) for t,_,_ in choices if t)
        def score(row):
            word,avg,low=row
            count=votes[key(word)]
            return avg+.08*low+.075*min(count-1,1)+.035*max(0,count-2)+(.018 if row==stronger else 0)
        winner=max(choices,key=score)
        # When glyphs agree after normalization, retain the original rendering's
        # punctuation width and spaces. The review model can strip both.
        if key(winner[0])!=key(best[0]) or best[1]<.90:best=winner
        same=votes[key(best[0])]>=2
    word,avg,low=best
    if not word or avg<.70 or (not same and avg<.88):
        return '',True,emoji
    # When only whitespace differs, preserve identifiable English word breaks.
    if re.search(r'[A-Za-z]',word):
        spaced=[s for s,c,_ in choices if c>=.91 and key(s)==key(word) and re.search(r'[A-Za-z] [A-Za-z]',s)]
        if spaced:word=spaced[0]
    if not name:word=restore_spaces(word,pixels)
    return word+'.'*dots,not same or avg<.90 or low<.38,emoji

