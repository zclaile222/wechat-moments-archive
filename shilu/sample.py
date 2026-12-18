"""Fictional local demo. Draw an independent feed so the real OCR pipeline gets exercised."""
import datetime as dt
import os
from functools import lru_cache
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
from .desktop import Screen
from .files import now
from . import vision as v

@lru_cache(10)
def font(size):
    base=Path(os.environ.get('WINDIR',r'C:\Windows'))/'Fonts'
    for fn in ('msyh.ttc','msyh.ttf','simhei.ttf','simsun.ttc'):
        if (base/fn).is_file():return ImageFont.truetype(str(base/fn),size)
    return ImageFont.load_default(size)

def strip(cycle=1):
    feed=[
        ("岸边工作室","诚聘一位平面设计师，欢迎发作品集。","3分钟前",0,"","#7f6a9e"),
        ("青禾小店","新品上架，春日陶杯有了三种颜色。","20分钟前",3,"小芽　喜欢这个颜色" if cycle else "","#c3694b"),
        ("林间烘焙","求推荐可以定制纸盒的供应商，首批采购五百个。","1小时前",0,"青禾　我这里有样品","#3b8b72"),
        ("坐标空间","周六下午的手作分享会开放报名，限二十人。","3小时前",-1,"","#567eae"),
        ("一川","和家人去海边散步，随手拍了一张日落。","5小时前",1,"","#89705b"),
        ("纸页书店","寻找合作伙伴，一起办社区读书会。","9小时前",0,"","#b28949"),
        ("小满花园","今天的第一束花，送给早起的人。","15小时前",0,"","#b16974"),
        ("旧时钟","这条属于昨天，不应出现在日览里。","昨天",0,"","#587085")]
    if not cycle:feed=feed[1:]
    bg=(30,30,31)
    im=Image.new('RGB',(696,4000),bg)
    draw=ImageDraw.Draw(im)
    def label(x,y,text,sz,col):draw.text((x,y),text,font=font(sz),fill=col,anchor='lt')
    draw.rectangle((0,0,696,322),'#163c38')
    draw.ellipse((441,-160,802,202),'#2c6257')
    draw.ellipse((528,-78,722,116),'#e2b971')
    for j in range(4):draw.arc((-145,85+j*27,800,655+j*27),189,350,'#69a38f',2)
    label(42,60,"拾录   /   演示",29,"#f5f9ee")
    label(42,111,"所有人物、文字与画面均为虚构",16,"#c4ddd1")
    y=375
    for who,body,clock,pics,reply,col in feed:
        if y!=375:draw.line((30,y-30,669,y-30),fill=(58,58,59))
        draw.rounded_rectangle((30,y,79,y+49),radius=7,fill=col)
        label(44,y+13,who[0],22,'white')
        label(95,y+4,who,18,"#91aaca")
        label(95,y+33,body,18,"#e3e3e4")
        f=y+81
        if pics:
            w,h=(154,154) if pics==3 else (264,166)
            for i in range(abs(pics)):
                l,t=95+i*(w+6),y+66
                fill=('#dec7ae','#a0c6bc','#90aac8')[i]
                draw.rectangle((l,t,l+w-1,t+h-1),fill)
                if pics==3:
                    draw.ellipse((l+25,t+108,l+126,t+127),'#635446')
                    draw.ellipse((l+87,t+52,l+122,t+89),outline='#f8efdf',width=8)
                    draw.rounded_rectangle((l+36,t+46,l+101,t+115),radius=15,fill='#f8efdf')
                    draw.rectangle((l+36,t+43,l+101,t+71),'#f8efdf')
                    draw.ellipse((l+36,t+36,l+101,t+53),'#e9e0cf')
                    draw.ellipse((l+41,t+40,l+96,t+50),'#8d5833')
                    draw.ellipse((l+60,t+67,l+79,t+86),('#c5784b','#4e887f','#42688a')[i])
                else:
                    draw.rectangle((l,t,l+w-1,t+93),'#cf8561' if pics==1 else '#234e50')
                    draw.ellipse((l+155,t+23,l+205,t+73),'#fce2ae')
                    draw.polygon([(l,t+69),(l+64,t+43),(l+208,t+95),(l,t+111)],'#366560')
                    draw.rectangle((l,t+99,l+w-1,t+h-1),'#3c7e87')
                    for z in range(5):draw.line((l+148+z*5,t+105+z*8,l+225-z*5,t+105+z*8),'#d2bf8b',2)
                    if pics<0:
                        x,m=l+w//2,t+h//2
                        draw.ellipse((x-25,m-25,x+25,m+25),'#294240',outline='white',width=2)
                        draw.polygon([(x-6,m-9),(x-6,m+9),(x+10,m)],'white')
                f=t+h+24
        label(95,f-8,clock,15,'#98989a')
        draw.rounded_rectangle((630,f-12,669,f+12),radius=5,fill='#303031')
        for cx in (645,654):draw.ellipse((cx-2,f-2,cx+2,f+2),'#91aaca')
        if reply:
            draw.rounded_rectangle((95,f+24,669,f+68),radius=5,fill='#29292b')
            label(110,f+38,reply,16,'#b8cbdf')
        y=f+(127 if reply else 66)
    return im,y

def demo(track,cycle):
    im,end=strip(cycle)
    at=now().replace(hour=15,minute=30,second=0,microsecond=0)
    track.info=dict(background=[30,30,31],theme="虚构画面",dpi=120)
    for pos in range(0,end,375):
        frame=im.crop((0,pos,696,pos+904))
        state=track.put(Screen(frame,frame),at)
        if state=='end':break
        at+=dt.timedelta(seconds=1)
    return track

