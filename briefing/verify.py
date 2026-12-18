"""Read-only self-check against generated fixtures. Never connect to a network or an account."""
from concurrent.futures import ThreadPoolExecutor
import gc
from contextlib import closing
from pathlib import Path
import json
import shutil
import tempfile
import time
import tkinter as tk
from openpyxl import load_workbook
import archive
from .runtime import demonstrate,save,load,Settings

def check_bundle(out,app_class):
    if out.exists() and any(out.iterdir()):raise ValueError("请选择空的自检输出目录")
    out.mkdir(parents=True,exist_ok=True)
    stage="start"
    checks=[]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            stage="demo"
            with ThreadPoolExecutor(max_workers=1) as pool:
                lib,first,second=pool.submit(demonstrate,root/"演示结果").result(timeout=90)
            if "本地 BGE" not in first["mode"]:raise ValueError("offline model unavailable")
            assert second["updates"]==2 and second["fresh"]==1 and second["repeats"]==1
            assert first["repeats"]==1 and second["total"]>=9
            checks+=["AI model loaded","two input batches, duplicate file and updated entries"]
            if first["errors"]:checks.append("OCR or media unavailable; check local Windows language components")
            else:
                assert second["total"]==12
                with closing(archive.connect(lib)) as db:
                    assert db.execute("SELECT count(*) FROM entries WHERE kind='视频画面' AND length(body)>0").fetchone()[0]==2
                    assert db.execute("SELECT count(*) FROM entries WHERE kind='图片区域' AND length(body)>0").fetchone()[0]==1
                checks.append("Windows OCR and video decoding")
            stage="export"
            book=load_workbook(lib/"资料明细.xlsx",read_only=True)
            try:
                assert len(book.worksheets)==6 and len(list(book["版本记录"].values))==5
                assert "本地 BGE" in (lib/"今日简报.html").read_text(encoding="utf8")
            finally:book.close()
            checks.append("Excel round-trip, history and HTML")
            stage="profile"
            cfg=Settings(kind="wecom",corp="fiction",secret="FAKE-TEMPORARY-TEST",destination=str(root),seconds=300)
            prof=root/"test.dat"
            save(cfg,prof)
            assert cfg.secret.encode() not in prof.read_bytes() and cfg==load(prof)
            prof.unlink()
            checks.append("per-user settings protection")
            stage="UI"
            def wait_for(test,seconds=40):
                deadline=time.monotonic()+seconds
                while not test():
                    if time.monotonic()>deadline:raise TimeoutError()
                    win.update()
                    time.sleep(.035)
            source=root/"测试输入"
            source.mkdir()
            (source/"first.csv").write_text("昵称,正文\n示例一,新品已上架\n",encoding="utf8")
            win=tk.Tk()
            win.withdraw()
            app=app_class(win,profile=prof,autoopen=False)
            app.source.set(str(source))
            app.dest.set(str(root/"输出"))
            app.sec.set("5")
            app.remember.set(True)
            app.go.invoke()
            wait_for(lambda:app.saved and prof.is_file())
            checks.append("desktop setup with saved local source")
            stage="watch"
            (source/"second.txt").write_text("自动监视测试独立文本",encoding="utf8")
            wait_for(lambda:"自动监视测试独立文本" in (app.library/"今日简报.html").read_text(encoding="utf8"))
            app.pause.invoke()
            wait_for(lambda:app.worker is None)
            app.close()
            checks.append("arriving file processed without Import button, clean stop")
            stage="resume"
            del app,win
            gc.collect()
            (source/"third.csv").write_text("姓名,内容\n虚构演示,重启后新增一条\n",encoding="utf8")
            win=tk.Tk()
            win.withdraw()
            app=app_class(win,profile=prof,autoopen=False)
            wait_for(lambda:app.library and "重启后新增一条" in (app.library/"今日简报.html").read_text(encoding="utf8"))
            app.stop()
            wait_for(lambda:app.worker is None)
            app.forget_profile()
            assert not prof.exists()
            app.close()
            checks.append("reopened, processed pending input, cleared isolated test profile")
        (out/"passed.txt").write_text("\n".join(checks),encoding="utf8")
    except Exception as e:
        (out/"failed.txt").write_text(f"{stage}: {type(e).__name__}",encoding="utf8")
        raise

