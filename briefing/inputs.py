"""Read only completed, explicitly selected inputs. Each unit points back to its source."""
import asyncio
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
import json
import re
from PIL import ImageChops
import archive
import media

@dataclass
class Unit:
    loc:str
    body:str=""
    person:str=""
    shown:str=""
    key:str=""
    interaction:str=""
    url:str=""
    note:str=""
    assets:str=""
    source_type:str="记录"
    instance:str=""

class InputProblem(Exception):
    pass

ALIASES={
    "key":"动态id 记录id 动态编号 记录编号 唯一编号 moment_id post_id record_id id",
    "body":"正文 文本 内容 消息 描述 详情 产品描述 文案 动态 朋友圈 朋友圈内容 动态内容 动态正文 发布内容 发布文案 信息内容 文字 标题 text content body message title",
    "person":"昵称 显示名 姓名 好友 好友昵称 发布人 发布者 作者 名字 备注名 用户名 用户 成员 客户 客户名称 客户姓名 person contact customer nickname publisher name author creator user",
    "shown":"时间 日期 发布时间 发布日期 发表时间 创建时间 发表日期 显示时间 shown time date create_time created_at timestamp published_at",
    "url":"网址 网页地址 来源链接 原文链接 链接 link url",
    "interaction":"评论 可见评论 互动 评论内容 点赞 赞 comments likes interaction",
}

def cell(v):
    if v is None:return ""
    if isinstance(v,str):return v.strip()
    if isinstance(v,(dict,list)):return json.dumps(v,ensure_ascii=False,sort_keys=True)
    return str(v).strip()

def mapping(header,custom):
    norm=[re.sub(r"\s","",str(h)).casefold() for h in header]
    names={key:[re.sub(r"\s","",custom[key]).casefold()] if custom.get(key) else words.split() for key,words in ALIASES.items()}
    inds={}
    for k,options in names.items():
        ids=[i for i,n in enumerate(norm) if n in options]
        if k in ("key","body") and ids:
            # Explicit body fields take precedence over titles.
            first=min(ids,key=lambda i: options.index(norm[i]))
            if norm.count(norm[first])>1:
                raise InputProblem("存在重复的关键列名，请调整来源表头")
            ids=[first]
        inds[k]=ids if k=="interaction" else ids[:1]
    return inds

def from_row(loc,header,values,inds):
    fields={}
    for k,positions in inds.items():
        present=[(header[i],cell(values[i])) for i in positions if i<len(values) and cell(values[i])]
        fields[k]=" · ".join(f"{label} {v}" if len(positions)>1 else v for label,v in present)
    note=""
    if not fields["body"]:
        if not any(fields.values()):note="未识别字段，按源行列示"
        else:note="正文为空或未映射"
        fields["body"]="\n".join(f"{cell(header[i]) if i<len(header) and header[i] else '列'+str(i+1)}  {cell(v)}"
                                  for i,v in enumerate(values) if cell(v))
    if len(fields["body"])>200000: raise InputProblem("单条内容过长，已保留原件")
    return Unit(loc,**fields,note=note)

def records_from_table(p,custom):
    n=0
    with closing(archive.sheet(p)) as tables:
        for name,rows in tables:
            header=None
            for number,row in enumerate(rows,1):
                if len(row)>200 or number>100001: raise InputProblem("表格超过 200 列或 10 万数据行")
                if not any(cell(v) for v in row):continue
                if header is None:
                    header=list(map(cell,row))
                    inds=mapping(header,custom)
                    continue
                n+=1
                yield from_row(f"{name} · 第 {number} 行",header,row,inds)
    if n==0:raise InputProblem("表格中未找到数据行")

def from_json(p,custom):
    try:
        text=archive.decode(p)
        if p.suffix.lower()==".jsonl":
            entries=[(i,json.loads(line)) for i,line in enumerate(text.splitlines(),1) if line.strip()]
        else:
            data=json.loads(text)
            if isinstance(data,dict):
                group=next((data[k] for k in ("records","items","moment_list","data") if isinstance(data.get(k),list)),None)
                data=group if group is not None else [data]
            if not isinstance(data,list):raise InputProblem("JSON 顶层应为对象或对象数组")
            entries=list(enumerate(data,1))
        if not entries:raise InputProblem("JSON 中没有记录")
        for i,rec in entries:
            if not isinstance(rec,dict) or not rec: raise InputProblem(f"第 {i} 项不是有效记录")
            if isinstance(rec.get("text"),dict):
                rec["text"]=rec["text"].get("content","")
            if isinstance(rec.get("link"),dict):
                rec["link"]=rec["link"].get("url","")
            header=list(rec)
            yield from_row(f"第 {i} 项",header,list(rec.values()),mapping(header,custom))
    except json.JSONDecodeError:
        raise InputProblem("JSON 格式不完整或无效") from None

def read_video(p,check):
    """Sample the full timeline, keeping the original even for unsupported codecs."""
    try:from .windows_media import frames
    except ImportError:frames=None
    if frames is not None:
        engine=media.engine()
        prev=None
        try:
            with closing(frames(p,check)) as src:
                for at,im in src:
                    small=im.convert("L").resize((140,100))
                    if prev is not None and sum(ImageChops.difference(small,prev).histogram()[12:])<35:continue
                    prev=small
                    im.thumbnail((3000,3000))
                    text=asyncio.run(media.recognize(im,engine))
                    yield Unit(f"{at:.2f} 秒",text,note="每约 2 秒取样，跳过相似画面，未转写声音",source_type="视频画面")
        except InterruptedError:raise
        except (ValueError,OSError,RuntimeError):
            raise InputProblem("系统未能读取视频，请确认本机可播放。已保留原件。") from None
        if prev is None:raise InputProblem("没有可定位的视频帧")
        return
    import av
    fmt={".mkv":"matroska",".webm":"matroska",".avi":"avi"}.get(p.suffix.lower(),"mov")
    engine=media.engine()
    prev=None
    first=None
    due=0
    with p.open("rb") as f,av.open(f,format=fmt,options={"protocol_whitelist":"pipe"}) as container:
        for frame in container.decode(video=0):
            check()
            if frame.time is None:continue
            if first is None:first=frame.time
            at=frame.time-first
            if at+.001<due:continue
            due=at+2
            im=frame.to_image()
            small=im.convert("L").resize((140,100))
            if prev is not None and sum(ImageChops.difference(small,prev).histogram()[12:])<35:continue
            prev=small
            im.thumbnail((3000,3000))
            text=asyncio.run(media.recognize(im,engine))
            yield Unit(f"{at:.2f} 秒",text,note="每约 2 秒取样，跳过相似画面，未转写声音",source_type="视频画面")
    if first is None:raise InputProblem("没有可定位的视频帧")

def extract(p,custom,check):
    kind=archive.kind(p)
    if kind=="表格":yield from records_from_table(p,custom)
    elif kind=="图片":
        for loc,text,note in media.scan(p):
            yield Unit(loc,text,note=note,source_type="图片区域")
    elif kind=="视频":
        yield from read_video(p,check)
    elif p.suffix.lower() in (".json",".jsonl"):
        yield from from_json(p,custom)
    elif kind=="文本":
        text=archive.decode(p)
        if not text.strip():raise InputProblem("文本为空")
        for off in range(0,len(text),12000):
            yield Unit(f"字符 {off+1}–{min(off+12000,len(text))}",text[off:off+12000],source_type="文本段")
    else:raise InputProblem("该格式暂不解析")

