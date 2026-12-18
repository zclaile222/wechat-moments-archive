"""Process-scoped scan loop. No system-level job, scheduled task or login hook."""
from dataclasses import dataclass,asdict,field
from datetime import datetime
from pathlib import Path
import json
import os
import tempfile
import threading
import time
from . import demo
from .engine import Engine,one_line_error
from .inputs import InputProblem
from .topics import DEFAULT,parse_topics
from .wecom import Client

def profile_path():
    return Path(os.environ["LOCALAPPDATA"])/"MomentsBrief"/"profile.dat"

@dataclass
class Settings:
    kind:str="folder"
    source:str=""
    destination:str=""
    seconds:int=30
    topics:str=DEFAULT
    custom:dict=field(default_factory=dict)
    corp:str=""
    secret:str=field(default="",repr=False)
    days:int=7
    interactions:bool=True
    media:bool=True

    def validate(self):
        if self.kind not in ("folder","wecom"):raise InputProblem("来源不正确")
        if not self.destination.strip() or not Path(self.destination).is_absolute():
            raise InputProblem("请选择本机结果目录")
        if str(self.destination).startswith(("\\\\","//")):
            raise InputProblem("请把资料库放在本地磁盘")
        if self.kind=="folder":
            if not self.source.strip() or not Path(self.source).is_absolute():
                raise InputProblem("请选择授权输入目录")
            if str(self.source).startswith(("\\\\","//")):
                raise InputProblem("请选择已同步到本机的输入目录")
            self.corp=self.secret=""
        if self.kind=="wecom":
            if not self.corp.strip() or not self.secret.strip():raise InputProblem("请填写获授权的企业 ID 和自建应用 Secret")
            if not 1<=self.days<=29:raise InputProblem("回看天数为 1–29 天")
            self.custom={}
            self.source=""
        if not (300 if self.kind=="wecom" else 5)<=self.seconds<=86400:
            raise InputProblem("间隔范围为本地 5–86400 秒、企业微信 300–86400 秒")
        parse_topics(self.topics)

    @property
    def root(self):
        p=Path(self.destination)
        return p if p.name.casefold()=="dailydata" else p/"DailyData"

    def engine(self,stop,notify):
        self.validate()
        args=dict(stop=stop,notify=notify,topics=self.topics,custom=self.custom)
        if self.kind=="folder":
            return Engine(self.root,folder=self.source,**args)
        client=Client(self.corp,self.secret,interactions=self.interactions,media=self.media)
        return Engine(self.root,client=client,lookback=self.days,**args)

def save(config,path=None):
    import win32crypt
    config.validate()
    p=path or profile_path()
    p.parent.mkdir(parents=True,exist_ok=True)
    sealed=win32crypt.CryptProtectData(json.dumps(asdict(config),ensure_ascii=False).encode("utf8"),
                                     "MomentsBrief v0.3",None,None,None,1)
    with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as tmp:
        tmp.write(sealed)
    try:os.replace(tmp.name,p)
    finally:Path(tmp.name).unlink(missing_ok=True)

def load(path=None):
    import win32crypt
    p=path or profile_path()
    desc,raw=win32crypt.CryptUnprotectData(p.read_bytes(),None,None,None,1)
    if desc!="MomentsBrief v0.3":raise InputProblem("配置文件不匹配")
    settings=Settings(**json.loads(raw))
    settings.validate()
    return settings

class Runner:
    """Only one worker calls the engine. Wake requests are coalesced."""
    def __init__(self,cfg,emit):
        self.cfg=cfg
        self.emit=emit
        self.stop=threading.Event()
        self.wake=threading.Event()
        self.manual=threading.Event()
        self.thread=threading.Thread(target=self._work,daemon=True)

    def cancel(self):
        self.stop.set()
        self.wake.set()

    def check_now(self):
        self.manual.set()
        self.wake.set()

    def set_interval(self,seconds):
        if not (300 if self.cfg.kind=="wecom" else 5)<=seconds<=86400:raise InputProblem("超出间隔范围")
        self.cfg.seconds=seconds
        self.wake.set()

    def _work(self):
        try:
            self.emit("state","正在加载本地中文模型")
            engine=self.cfg.engine(self.stop,lambda m:self.emit("state",m))
            while not self.stop.is_set():
                self.wake.clear()
                force=self.manual.is_set()
                self.manual.clear()
                try:
                    result=engine.run(force=force,interval=self.cfg.seconds)
                    self.emit("done",result)
                    if result["pause"]:
                        self.emit("error","已停止自动检查。请按记录核对授权、出口 IP 或接口限额，再重新开始。")
                        break
                except InterruptedError:break
                except InputProblem as e:
                    self.emit("error",one_line_error(e))
                    break
                except Exception as e:
                    self.emit("error",one_line_error(e))
                finish=time.monotonic()
                while not self.stop.is_set() and not self.manual.is_set():
                    remaining=self.cfg.seconds-(time.monotonic()-finish)
                    if remaining<=0:break
                    self.emit("due",datetime.fromtimestamp(time.time()+remaining).strftime("%H:%M:%S"))
                    self.wake.wait(remaining)
                    self.wake.clear()
        except Exception as e:self.emit("error",one_line_error(e))
        finally:self.emit("idle","已停止")

def demonstrate(base,notify=lambda msg:None):
    base=Path(base)
    if base.exists() and any(base.iterdir()):raise InputProblem("虚构演示请使用空目录")
    folder=base/"虚构输入"
    root=base/"示例日报"
    demo.seed(folder)
    work=Engine(root,folder=folder,demo=True,notify=notify)
    first=work.run(settle=0)
    demo.update(folder)
    second=work.run(settle=0)
    return root,first,second

