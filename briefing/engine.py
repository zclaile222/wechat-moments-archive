"""Idempotent local ingestion and versioned reporting for one explicitly chosen source."""
from contextlib import closing,contextmanager
from dataclasses import dataclass,asdict,field
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import os
import sqlite3
import stat
import time
import threading
import zipfile

import archive
from .inputs import extract,InputProblem
from .topics import Matcher,DEFAULT
from .wecom import RemoteError,DAY
from . import reporting

def date():
    return datetime.now().astimezone().date().isoformat()

def fp(*data):
    return hashlib.sha256(json.dumps(data,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def plain(path):
    info=path.lstat()
    return stat.S_ISREG(info.st_mode) and not (getattr(info,"st_file_attributes",0)&0x400)

def signature(p):
    info=p.stat()
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}"

def check_dirs(root,source):
    if root.is_relative_to(source) or source.is_relative_to(root):
        raise InputProblem("输出库与输入目录不能相同，也不能互相包含")
    if source.parent==source:
        raise InputProblem("请指定独立的业务输出目录，请勿选择整盘")

def one_line_error(e):
    if isinstance(e,InputProblem):return str(e)[:230]
    if isinstance(e,PermissionError):return "访问被拒绝或文件被占用"
    if isinstance(e,FileNotFoundError):return "目录或文件暂不可用"
    if isinstance(e,UnicodeError):return "不支持的文本编码"
    if isinstance(e,zipfile.BadZipFile):return "表格损坏、加密或尚未保存完成"
    if isinstance(e,sqlite3.Error): return "索引不可用，请检查权限、磁盘和备份"
    if isinstance(e,OSError) and e.errno==28:return "磁盘空间不足"
    if isinstance(e,RuntimeError) and "OCR" in str(e):return "本机缺少可用的中文 OCR"
    return "未能完成处理（"+type(e).__name__+"）"

@dataclass
class Stats:
    fresh:int=0
    updates:int=0
    repeats:int=0
    pieces:int=0
    errors:int=0
    waiting:int=0
    skipped:int=0
    complete:bool=True
    pause:bool=False
    notes:list=field(default_factory=list)
    def problem(self,name,error):
        self.errors+=1
        if len(self.notes)<30:self.notes.append([name,error])

@contextmanager
def locked(root):
    import msvcrt
    root.mkdir(parents=True,exist_ok=True)
    with (root/".active").open("a+b") as f:
        f.seek(0)
        try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise InputProblem("另一个进程正在写入这个资料库") from None
        try:yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)

def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT);
        CREATE TABLE IF NOT EXISTS sources(
            path TEXT PRIMARY KEY,signature TEXT,sha TEXT,status TEXT,problem TEXT);
        CREATE TABLE IF NOT EXISTS entries(
            id INTEGER PRIMARY KEY,series TEXT NOT NULL,version INTEGER NOT NULL,revision TEXT NOT NULL,
            stamp TEXT,sha TEXT REFERENCES files(hash),loc TEXT,body TEXT,person TEXT,shown TEXT,sourceid TEXT,
            interaction TEXT,url TEXT,note TEXT,assets TEXT,kind TEXT,topic TEXT,excerpt TEXT,method TEXT,
            flags TEXT,score REAL,model TEXT,UNIQUE(series,version));
        CREATE TABLE IF NOT EXISTS heads(series TEXT PRIMARY KEY,id INTEGER REFERENCES entries);
        CREATE TABLE IF NOT EXISTS origins(
            sha TEXT REFERENCES files(hash),loc TEXT,entry INTEGER REFERENCES entries(id),PRIMARY KEY(sha,loc,entry));
        CREATE TABLE IF NOT EXISTS assets(ref TEXT PRIMARY KEY,rel TEXT,hash TEXT);
        CREATE TABLE IF NOT EXISTS runs(
            id INTEGER PRIMARY KEY,stamp TEXT,kind TEXT,fresh INTEGER,updates INTEGER,errors INTEGER,complete INTEGER,details TEXT);
        CREATE INDEX IF NOT EXISTS idx_entries_stamp ON entries(stamp);
    """)

def get(db,k,default=""):
    row=db.execute("SELECT v FROM settings WHERE k=?",(k,)).fetchone()
    return row["v"] if row else default

def put(db,k,v):
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",(k,str(v)))

def attach(root,db,identity):
    current=get(db,"identity")
    if current and current!=identity:
        raise InputProblem("此库已绑定其他来源，请另选空的输出目录")
    if not current:
        if db.execute("SELECT 1 FROM files LIMIT 1").fetchone():
            raise InputProblem("该目录有旧版索引，请另选新目录，不要覆盖原库")
        with db:put(db,"identity",identity)

def write_unit(db,sha,u,model,stamp):
    # Only source-supplied identifiers permit cross-file identity matching.
    series=fp("id",u.instance,u.key) if u.key else fp("origin",sha,u.loc)
    revision=fp(u.person,u.shown,u.body,u.interaction,u.url,u.assets,u.note,sha if u.instance else "")
    old=db.execute("SELECT e.* FROM heads h JOIN entries e ON e.id=h.id WHERE h.series=?",(series,)).fetchone()
    if old and old["revision"]==revision:
        ident=old["id"]
        state="repeats"
    else:
        analysis=model.analyze(u.body)
        state="updates" if old else "fresh"
        cur=db.execute("""INSERT INTO entries(series,version,revision,stamp,sha,loc,body,person,shown,sourceid,
                        interaction,url,note,assets,kind,topic,excerpt,method,flags,score,model)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (series,old["version"]+1 if old else 1,revision,stamp,sha,u.loc,u.body,u.person,u.shown,u.key,
             u.interaction,u.url,u.note,u.assets,u.source_type,analysis.topic,analysis.excerpt,analysis.method,
             analysis.flags,analysis.match,model.version))
        ident=cur.lastrowid
        db.execute("INSERT OR REPLACE INTO heads VALUES(?,?)",(series,ident))
    db.execute("INSERT OR IGNORE INTO origins VALUES(?,?,?)",(sha,u.loc,ident))
    return state

class Engine:
    def __init__(self,root,*,folder=None,client=None,topics=DEFAULT,custom=None,stop=None,local_ai=True,
                 notify=lambda message:None,demo=False,lookback=7):
        if (folder is None)==(client is None):
            raise InputProblem("请选择一个数据源")
        self.root=Path(root).resolve()
        self.folder=Path(folder).resolve() if folder is not None else None
        self.client=client
        self.stop=stop or threading.Event()
        self.notify=notify
        self.demo=demo
        self.topics=topics
        self.custom=custom or {}
        self.lookback=int(lookback)
        if not 1<=self.lookback<=29:raise InputProblem("回看天数需为 1–29 天")
        if self.folder is not None:
            check_dirs(self.root,self.folder)
            self.identity=("demo-" if demo else "folder-")+fp(os.path.normcase(str(self.folder)))
            self.kind="虚构样本" if demo else "本地授权目录"
        else:
            self.identity=client.identity
            self.kind="企微 · 可见发表记录"
        self.model=Matcher(topics,local_ai)
        self.retry={}
        self.refresh_due=True

    def check(self):
        if self.stop.is_set():raise InterruptedError()

    def _init(self,db):
        setup(db)
        attach(self.root,db,self.identity)
        with db:
            previous=get(db,"mapping")
            if previous and previous!=fp(self.custom):
                raise InputProblem("此库的字段映射不同，请恢复原映射或选一个新库重建")
            put(db,"mapping",fp(self.custom))
            put(db,"kind",self.kind)
            put(db,"model",self.model.mode)
            put(db,"topic_order",json.dumps(list(self.model.topics),ensure_ascii=False))
            for row in db.execute("SELECT id,body FROM entries WHERE model<>?",(self.model.version,)):
                self.check()
                a=self.model.analyze(row["body"])
                db.execute("UPDATE entries SET topic=?,excerpt=?,method=?,flags=?,score=?,model=? WHERE id=?",
                           (a.topic,a.excerpt,a.method,a.flags,a.match,self.model.version,row["id"]))

    def _local(self,db,st,settle,force):
        if not self.folder.is_dir():raise InputProblem("上游目录不可用，保留上次成功结果")
        if self.folder.resolve()!=self.folder:
            raise InputProblem("来源目录指向发生变化，已暂停读取")
        entries=[]
        for p in self.folder.iterdir():
            self.check()
            if p.name.startswith((".","~$")):continue
            try:
                if not plain(p) or archive.kind(p)=="其他":
                    st.skipped+=1
                    continue
                sig=signature(p)
                last=db.execute("SELECT * FROM sources WHERE path=?",(p.name,)).fetchone()
                if last and sig==last["signature"]:
                    if last["status"]=="ok":
                        cached=db.execute("SELECT rel,size FROM files WHERE hash=?",(last["sha"],)).fetchone()
                        if cached:
                            stored=self.root/cached["rel"]
                            if stored.exists() and stored.stat().st_size==cached["size"]:
                                if not force or (archive.digest(stored)==last["sha"] and archive.digest(p)==last["sha"]):
                                    continue
                    elif not force and time.monotonic()<self.retry.get(p.name,0):
                        st.problem(p.name,last["problem"])
                        continue
                entries.append((p.stat().st_mtime_ns,p.name,p,sig,last))
            except OSError as e:st.problem(p.name,one_line_error(e))
        if entries and self.stop.wait(settle):raise InterruptedError()
        for _,_,p,sig,last in sorted(entries):
            self.check()
            sha=""
            try:
                if not plain(p) or signature(p)!=sig:
                    st.waiting+=1
                    continue
                self.notify("整理文件 · "+p.name[:48])
                sha,target,old=archive.preserve(db,self.root,p)
                if signature(p)!=sig:
                    st.waiting+=1
                    continue
                counts={"fresh":0,"updates":0,"repeats":0}
                stamp=archive.now()
                with db:
                    # A known file can return to a previous revision. Re-evaluate IDs only
                    # when a watched path has changed, never for a newly named copy.
                    restored=bool(last and last["sha"]!=sha and p.suffix.lower() in
                                  (".csv",".tsv",".xlsx",".json",".jsonl"))
                    if old and old["state"]=="已索引" and not restored:
                        counts["repeats"]+=1
                    else:
                        distinct={}
                        for unit in extract(target,self.custom,self.check):
                            self.check()
                            if unit.key:
                                values=(unit.person,unit.body,unit.shown,unit.url,unit.interaction)
                                if unit.key in distinct and distinct[unit.key]!=values:
                                    raise InputProblem("同一文件含多行不同内容共用同一记录 ID，无法判定版本")
                                distinct[unit.key]=values
                            counts[write_unit(db,sha,unit,self.model,stamp)]+=1
                        if not sum(counts.values()):raise InputProblem("未找到可解析的记录")
                    if signature(p)!=sig:raise InputProblem("读取期间文件已变化，将重试")
                    db.execute("UPDATE files SET state='已索引' WHERE hash=?",(sha,))
                    db.execute("INSERT OR REPLACE INTO sources VALUES(?,?,?,'ok','')",(p.name,sig,sha))
                    db.execute("INSERT INTO events VALUES(?,?,?,?,?)",
                               ("目录",stamp,p.name,sha,"已检查重复文件" if not counts["updates"] and not counts["fresh"] else "已索引"))
                    if counts["updates"] or counts["fresh"] or not old or old["state"]!="已索引":
                        put(db,"last_input",stamp)
                    put(db,"latest_mtime",max(int(get(db,"latest_mtime","0")),int(p.stat().st_mtime)))
                st.pieces+=1
                for k,v in counts.items():setattr(st,k,getattr(st,k)+v)
                self.retry.pop(p.name,None)
            except InterruptedError:raise
            except Exception as e:
                why=one_line_error(e)
                st.problem(p.name,why)
                self.retry[p.name]=time.monotonic()+300
                with db:
                    if sha:
                        db.execute("UPDATE files SET state=? WHERE hash=? AND state<>'已索引'",("未解析 · "+why,sha))
                    db.execute("INSERT OR REPLACE INTO sources VALUES(?,?,?,'error',?)",(p.name,sig,sha,why))
                    db.execute("INSERT INTO events VALUES(?,?,?,?,?)",("目录",archive.now(),p.name,sha,why))

    def _asset(self,db,mid,role):
        name=fp(mid)
        old=db.execute("SELECT rel,hash FROM assets WHERE ref=?",(name,)).fetchone()
        if old:
            p=self.root/old["rel"]
            if p.is_file() and archive.digest(p)==old["hash"]:return old["rel"]
        data=self.client.call("media/get",{"media_id":mid})
        if data.startswith(b"\xff\xd8\xff"):ext=".jpg"
        elif data.startswith(b"\x89PNG\r\n\x1a\n"):ext=".png"
        elif data.startswith((b"GIF89a",b"GIF87a")):ext=".gif"
        elif data[:4]==b"RIFF" and data[8:12]==b"WEBP":ext=".webp"
        elif data[4:8]==b"ftyp" and data[8:11] not in (b"hei",b"mif",b"avi"):ext=".mp4"
        else:raise InputProblem("素材类型未识别")
        with TemporaryDirectory(dir=self.root) as tmp:
            p=Path(tmp)/(role+"-"+name[:14]+ext)
            p.write_bytes(data)
            sha,target,old=archive.preserve(db,self.root,p)
            rel=target.relative_to(self.root).as_posix()
            with db:
                if not old:db.execute("UPDATE files SET state='关联附件' WHERE hash=?",(sha,))
                db.execute("INSERT OR REPLACE INTO assets VALUES(?,?,?)",(name,rel,sha))
        return rel

    def _online(self,db,st):
        client=self.client
        client.calls=0
        client.check=self.check
        until=int(time.time())
        last=int(get(db,"wecom_time",0))
        if until<last:raise RemoteError("本机时间早于上次同步，请先校对系统时间")
        start=until-self.lookback*DAY
        if last:start=min(start,last-120)
        self.notify("正在核对企业微信可见发表记录")
        for row in client.moments(start,until):
            self.check()
            record,unit,gaps=client.assemble(row,lambda mid,role:self._asset(db,mid,role))
            self.check()
            with TemporaryDirectory(dir=self.root) as tmp:
                p=Path(tmp)/("企微-"+fp(unit.key)[:16]+".json")
                p.write_text(json.dumps(record,sort_keys=True,ensure_ascii=False,indent=2),encoding="utf8")
                sha,target,old=archive.preserve(db,self.root,p)
                with db:
                    stamp=archive.now()
                    action=write_unit(db,sha,unit,self.model,stamp)
                    setattr(st,action,getattr(st,action)+1)
                    db.execute("UPDATE files SET state='已索引' WHERE hash=?",(sha,))
                    if action!="repeats":
                        put(db,"last_input",stamp)
                        db.execute("INSERT INTO events VALUES(?,?,?,?,?)",("企微",stamp,p.name,sha,action))
                    if gaps:st.problem(p.name," · ".join(sorted(set(gaps)))[:230])
                st.pieces+=1
        with db:
            if not st.errors:put(db,"wecom_time",until)
            put(db,"range",f"{datetime.fromtimestamp(start):%Y-%m-%d %H:%M} 至 {datetime.fromtimestamp(until):%Y-%m-%d %H:%M}")
            put(db,"requested","、".join([s for v,s in [(client.fetch_media,"附件"),(client.fetch_interactions,"互动")] if v]) or "仅正文及链接")

    def run(self,*,settle=1.2,force=False,interval=30):
        """In-process work cycle. No persistent scheduling or OS registration."""
        self.check()
        with locked(self.root):
            archive.init(self.root)
            with closing(archive.connect(self.root)) as db:
                self._init(db)
                st=Stats()
                try:
                    if self.client:self._online(db,st)
                    else:self._local(db,st,settle,force)
                except InterruptedError:raise
                except Exception as e:
                    st.complete=False
                    if isinstance(e,RemoteError) and e.pause:st.pause=True
                    st.problem("数据源",one_line_error(e))
                stamp=archive.now()
                if st.waiting or st.errors:st.complete=False
                with db:
                    if st.complete:put(db,"last_complete",stamp)
                    put(db,"checked",stamp)
                    put(db,"interval",interval)
                    put(db,"notes",json.dumps(asdict(st),ensure_ascii=False))
                    db.execute("INSERT INTO runs(stamp,kind,fresh,updates,errors,complete,details) VALUES(?,?,?,?,?,?,?)",
                               (stamp,self.kind,st.fresh,st.updates,st.errors,st.complete,get(db,"notes")))
                    db.execute("DELETE FROM runs WHERE id<=(SELECT MAX(id)-1500 FROM runs)")
                self.check()
                signature=fp(date(),get(db,"last_input"),get(db,"model"),self.model.version,st.errors,st.waiting,
                             st.notes,st.skipped,get(db,"requested"),get(db,"range"),db.execute("SELECT count(*) FROM files").fetchone()[0])
                refresh=(signature!=get(db,"rendered") or not (self.root/reporting.BOOK).is_file()
                         or self.refresh_due or force or st.pieces>0 or (self.root/reporting.NEXT).exists())
                self.notify("正在生成简报")
                result=reporting.render(db,self.root,st,refresh)
                if result["excel_ok"]:
                    with db:put(db,"rendered",signature)
                self.refresh_due=not result["excel_ok"]
                return {**result,**asdict(st),"mode":self.model.mode,"stamp":stamp}

