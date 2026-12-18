"""Immutable file copies, per-import receipts and independently reviewable observations."""
import csv
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from contextlib import closing
from openpyxl import load_workbook, Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
import media

FIELDS = {"显示名":"昵称 姓名 好友 好友昵称 发布人 发布者 作者 名字 name author",
          "显示时间":"时间 日期 发布时间 发表时间 创建时间 time date",
          "正文":"正文 内容 动态内容 朋友圈内容 文字 文案 描述 text content",
          "互动":"评论 可见评论 互动 点赞 comments",
          "链接":"链接 来源链接 网址 url link"}
TYPES={"表格":".xlsx .csv .tsv","图片":".jpg .jpeg .png .bmp .gif .tif .tiff .webp",
       "视频":".mp4 .mov .m4v .mkv .avi .webm","文本":".txt .md .json .jsonl"}
def kind(p):
    return next((k for k,v in TYPES.items() if p.suffix.lower() in v.split()),"其他")

def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")

def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def connect(root):
    db=sqlite3.connect(root/"index.sqlite",timeout=8)
    db.row_factory=sqlite3.Row
    db.execute("pragma foreign_keys=on")
    return db

def init(root):
    (root/"originals").mkdir(parents=True,exist_ok=True)
    with closing(connect(root)) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS files(
            hash TEXT PRIMARY KEY, name TEXT, rel TEXT, size INTEGER, type TEXT, imported TEXT, state TEXT);
        CREATE TABLE IF NOT EXISTS events(
            batch TEXT, stamp TEXT, name TEXT, hash TEXT, outcome TEXT);
        CREATE TABLE IF NOT EXISTS observations(
            id INTEGER PRIMARY KEY, hash TEXT REFERENCES files, loc TEXT, person TEXT, shown TEXT,
            body TEXT, interaction TEXT, url TEXT, raw TEXT, gap TEXT,
            status TEXT DEFAULT '待核对', note TEXT DEFAULT '', UNIQUE(hash,loc));
        CREATE TABLE IF NOT EXISTS mappings(signature TEXT PRIMARY KEY, config TEXT);
        """)

def decode(p):
    if p.stat().st_size>12*1024**2:
        raise ValueError("样本文本超过 12 MB，请拆分副本")
    data=p.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("gb18030")

def sheet(p):
    if p.suffix.lower()==".xlsx":
        with zipfile.ZipFile(p) as z:
            if sum(v.file_size for v in z.infolist())>80*1024**2:
                raise ValueError("工作簿解压后超过 80 MB，请另存样本")
        book=load_workbook(p,read_only=True,data_only=False,keep_links=False)
        try:
            for s in book.worksheets:
                if s.sheet_state=="visible":
                    yield s.title,s.iter_rows(values_only=True)
        finally:
            book.close()
    else:
        yield p.suffix[1:],csv.reader(io.StringIO(decode(p),newline=""),
                                        delimiter="\t" if p.suffix.lower()==".tsv" else ",")

def suggest(headers):
    names=[x.strip().lower() for x in headers]
    return [next((i for i,n in enumerate(names) if n in [key]+aliases.split()),-1)
            for key,aliases in FIELDS.items()]

def parse(db,p,name,ask):
    t=kind(p)
    if t=="表格":
        count=0
        with closing(sheet(p)) as tables:
            for title,rows in tables:
                head=None
                for n,values in enumerate(rows,1):
                    if len(values)>200 or n>10001:
                        raise ValueError("超出单表 200 列或 10001 行，另存样本后重试")
                    row=["" if v is None else str(v) for v in values]
                    if not any(v.strip() for v in row):
                        continue
                    if head is None:
                        head=row
                        sig=json.dumps(head,ensure_ascii=False)
                        old=db.execute("SELECT config FROM mappings WHERE signature=?",(sig,)).fetchone()
                        mapping=ask(name,title,head,json.loads(old[0]) if old else suggest(head))
                        if mapping is None:
                            raise ValueError("已选仅归档。重新导入可再设置字段")
                        db.execute("INSERT OR REPLACE INTO mappings VALUES(?,?)",(sig,json.dumps(mapping)))
                        continue
                    fields=[row[i] if 0<=i<len(row) else "" for i in mapping]
                    raw="\n".join(f"{i+1} · {head[i] if i<len(head) else ''} = {v}"
                                  for i,v in enumerate(row) if v)
                    yield (f"{title} · 第 {n} 行",*fields,raw,
                           "核对字段及附件" if fields[2] else "正文为空或未映射，查看源行")
                    count+=1
        if not count:
            raise ValueError("未找到表头之后的数据行")
    elif t=="文本":
        text=decode(p)
        if not text.strip():
            raise ValueError("文本为空")
        for a in range(0,len(text),12000):
            yield (f"字符 {a+1}–{min(len(text),a+12000)}","","",text[a:a+12000],"","","","未拆分动态或访问链接")
    elif t in ("图片","视频"):
        for loc,text,gap in media.scan(p,t=="视频"):
            yield (loc,"","",text,"","","",gap if text else "未识别到文字。"+gap)
    else:
        raise ValueError("暂不解析此格式，已保留原件")

def preserve(db,root,src):
    if not src.is_file() or src.is_symlink():
        raise ValueError("请选择普通本地文件")
    before=src.stat()
    sha=digest(src)
    old=db.execute("SELECT * FROM files WHERE hash=?",(sha,)).fetchone()
    ext=src.suffix.lower() if kind(src)!="其他" else ".bin"
    rel=old["rel"] if old else f"originals/{sha}{ext}"
    target=root/rel
    if target.exists():
        if digest(target)!=sha:
            raise ValueError("库内原件校验失败，已停止写入该文件，请检查备份")
    else:
        with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as f:
            tmp=Path(f.name)
        try:
            shutil.copyfile(src,tmp)
            if digest(tmp)!=sha:
                raise ValueError("复制校验不一致，请等待文件保存完毕")
            tmp.rename(target)
        finally:
            tmp.unlink(missing_ok=True)
    if not old:
        with db:
            db.execute("INSERT INTO files VALUES(?,?,?,?,?,?,?)",
                       (sha,src.name,rel,before.st_size,kind(src),now(),"待解析"))
    return sha,target,old

def ingest(root,paths,ask=lambda name,title,h,m:m,progress=lambda s:None):
    batch=now()+"-"+uuid.uuid4().hex[:6]
    log=[]
    with closing(connect(root)) as db:
        for i,src in enumerate(paths,1):
            progress(f"{i} / {len(paths)}    {src.name}")
            sha=""
            try:
                sha,target,old=preserve(db,root,src)
                if old and old["state"]=="已索引":
                    result="重复文件，已核验原件"
                else:
                    count=0
                    with db:
                        for row in parse(db,target,src.name,ask):
                            db.execute("""INSERT INTO observations
                              (hash,loc,person,shown,body,interaction,url,raw,gap)
                              VALUES (?,?,?,?,?,?,?,?,?)""",(sha,*row))
                            count+=1
                        if not count:
                            raise ValueError("未提取可用画面")
                        db.execute("UPDATE files SET state='已索引' WHERE hash=?",(sha,))
                    result=f"已索引 {count} 条记录"
            except Exception as e:
                result=("仅归档 · " if sha else "失败 · ")+(str(e) or type(e).__name__)[:260]
                if sha:
                    with db:
                        db.execute("UPDATE files SET state=? WHERE hash=?",(result,sha))
            with db:
                db.execute("INSERT INTO events VALUES(?,?,?,?,?)",(batch,now(),src.name,sha,result))
            log.append(f"{src.name}    {result}")
    return log

QUERY="""SELECT o.id,f.type,f.name,o.loc,o.person,o.shown,o.body,o.interaction,o.url,
         o.status,o.note,o.gap,o.raw,f.imported,f.rel,f.hash
         FROM observations o JOIN files f ON f.hash=o.hash"""

def search(db,term="",status="全部"):
    where=[]
    args=[]
    if term:
        where.append("instr(lower("+"||char(10)||".join(
            ["name","loc","person","shown","body","interaction","url","note","raw","gap"])+"), lower(?))>0")
        args.append(term)
    if status!="全部":
        where.append("status=?")
        args.append(status)
    return db.execute(QUERY+(" WHERE "+" AND ".join(where) if where else "")+" ORDER BY id DESC",args)

def review(root,rid,status,note):
    with closing(connect(root)) as db, db:
        db.execute("UPDATE observations SET status=?,note=? WHERE id=?",(status,note,rid))

def export(root,dest):
    w=Workbook()
    w.remove(w.active)
    def tab(title,labels,widths,data):
        s=w.create_sheet(title)
        s.freeze_panes="B2"
        s.sheet_view.showGridLines=False
        for i,width in enumerate(widths,1):
            s.column_dimensions[get_column_letter(i)].width=width
        for n,row in enumerate(data,2):
            for i,value in enumerate(row,1):
                if isinstance(value,str):
                    value=re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]"," ",value)
                    if len(value)>32000:
                        value=value[:31950]+"…（已截断，请查看原件）"
                c=s.cell(n,i,value)
                if isinstance(value,str):
                    c.data_type="s"
                c.alignment=Alignment(vertical="top",wrap_text=True)
                if n%2==0:
                    c.fill=PatternFill("solid",fgColor="EDF6F4")
            s.row_dimensions[n].height=62
        for i,label in enumerate(labels.split(),1):
            c=s.cell(1,i,label)
            c.font=Font(color="FFFFFF",bold=True)
            c.fill=PatternFill("solid",fgColor="16594E")
        s.row_dimensions[1].height=25
        s.auto_filter.ref=s.dimensions

    with closing(connect(root)) as db:
        db.execute("BEGIN")
        tab("按来源明细","编号 类型 原名 来源定位 显示名 显示时间 正文或OCR候选 互动 链接 核对状态 人工备注 范围与缺口 源行全部非空值 首次导入时间 库内相对路径 SHA256",
            [9,9,26,25,18,20,48,24,27,14,30,32,45,29,38,68],search(db))
        tab("待核与补件","原名 位置 状态 范围与缺口 人工备注 库内相对路径",[32,26,14,48,35,45],
            db.execute("""SELECT name,loc,status,gap,note,rel FROM observations JOIN files USING(hash)
            WHERE status!='已核对' UNION ALL SELECT name,'整份文件','仅归档',state,'',rel FROM files WHERE state!='已索引'"""))
        tab("原件目录","原名 格式 字节 状态 首次导入时间 库内相对路径 SHA256",[30,12,16,44,28,44,68],
            db.execute("SELECT name,type,size,state,imported,rel,hash FROM files"))
        tab("批次记录","批次 导入时间 当次文件名 SHA256 结果",[38,28,32,68,48],
            db.execute("SELECT * FROM events ORDER BY rowid DESC"))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='capture_frames'").fetchone():
            tab("连续采集","采样时间 模式 轮次 屏序 初见文字行 备注 原件相对路径 SHA256",
                [29,10,10,10,16,23,44,68],db.execute("""SELECT stamp,mode,cycle,page,candidates,quality,rel,hash
                FROM capture_frames JOIN files USING(hash) ORDER BY id DESC"""))
    with tempfile.NamedTemporaryFile(dir=dest.parent,suffix=".xlsx",delete=False) as f:
        tmp=Path(f.name)
    try:
        w.save(tmp)
        tmp.rename(dest)
    finally:
        tmp.unlink(missing_ok=True)

