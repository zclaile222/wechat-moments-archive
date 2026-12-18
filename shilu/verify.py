"""Packaged self-test. Only synthetic fixtures, a hidden workbench and temporary directories."""
from pathlib import Path
import gc
import tempfile
import time
import tkinter as tk
from openpyxl import load_workbook
from .files import read,save
from .report import DATA,BOOK,HTML
from .index import validate_bundle
from .vision import has_windows_ocr

def require(cond):
    if not cond:raise RuntimeError("验证不通过")

def verify(out,app_class):
    out=out.resolve()
    if out.exists() and any(out.iterdir()):raise ValueError("请选择空的自检目录")
    out.mkdir(parents=True,exist_ok=True)
    checks=[]
    stage="local folder"
    try:
        from brief_app import App
        from briefing.verify import check_bundle
        check_bundle(out/"folder",lambda w,**kw:App(w,local_only=True,**kw))
        gc.collect()
        checks.append("folder")
        stage="workbench"
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            w=tk.Tk()
            w.withdraw()
            app=app_class(w,config=base/'local.json',autoopen=False)
            app.dest.set(str(base))
            app.select_real()
            app.controls()
            require(app.page["state"]=="disabled" and not app.repeat.get())
            def settle():
                deadline=time.monotonic()+125
                while app.busy:
                    if time.monotonic()>deadline:raise TimeoutError()
                    w.update()
                    time.sleep(.06)
            app.repeat.set(True)
            app.update_opts()
            require(app.back.get() and app.refresh.get() and app.back_box["state"]=="disabled")
            app.repeat.set(False)
            app.update_opts()
            checks.append("workbench")
            stage="demo"
            app.demo_btn.invoke()
            settle()
            require(app.last_source=="演示" and app.page["state"]=="normal")
            root=app.folder
            j=read(root/DATA)
            require(len(j['records'])==7 and len(j['runs'])==2)
            i=j['info']
            require('本地 BGE' in i['model'] and i["new"]==1 and bool(i['boundary']))
            if has_windows_ocr():require(i['updated']==1 and i['repeats']==5)
            require(sum(r['group']=='today' for r in j['records'])==6)
            require(sum(len(r['previews']) for r in j['records'])==5)
            require(sum(r['videoHint']=='播放图标' for r in j['records'])==1)
            require(all('旧时钟' not in r['person'] for r in j['records']))
            checks.extend(["ocr","offline model","day boundary","media","incremental"])
            stage="evidence"
            for run in j["runs"]:validate_bundle(root/run['folder'])
            require(all((root/x['src']).is_file() for r in j['records'] for x in [r,*r['frames'],*r['previews']]))
            html=(root/HTML).read_text('utf8')
            require("__HASH__" not in html and "__CONTENT__" not in html and "批次/" in html)
            book=load_workbook(root/BOOK,read_only=True)
            try:
                require(len(book.worksheets)==6 and len(list(book['当日可见'].values))==7)
                require(len(list(book["日期待核"].values))==2 and len(list(book["采集记录"].values))==3)
            finally:book.close()
            checks.extend(["evidence","html","excel"])
            stage="rebuild"
            app.topics="零售 | 新品上架，春日陶杯有了三种颜色。"
            app.export.invoke()
            settle()
            j=read(root/DATA)
            require(len(j['runs'])==2 and any(r['topic']=="零售" for r in j['records']))
            app.real.invoke()
            require(app.last_source=="现场" and app.page['state']=='disabled')
            app.close()
            require(not (base/'拾录资料').exists())
            checks.extend(["custom topics","isolated demo"])
        save(out/"passed.json",dict(ok=True,checks=checks,ocr=has_windows_ocr()))
    except Exception as exc:
        save(out/"failed.json",dict(ok=False,checks=checks,stage=stage,error=type(exc).__name__))
        raise

