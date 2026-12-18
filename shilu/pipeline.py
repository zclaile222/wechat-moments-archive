"""Single local capture/export transaction. Only verified, cropped evidence enters the index."""
import asyncio
from pathlib import Path
import tempfile
import threading
import uuid

from briefing.engine import locked
from briefing.topics import DEFAULT,parse_topics
from .desktop import Window,LayoutError
from .files import Issue,child,make_library,now,read,save
from .timeline import Timeline,replay,acquire
from .evidence import compile_evidence
from .index import accept,validate_bundle
from .report import render
from .upgrade import refresh_ocr


def stage_one(root,stop,emit,topics,produce,source):
    with tempfile.TemporaryDirectory(dir=root,prefix=".stage-") as tmp:
        tmp=Path(tmp)
        track=Timeline(child(tmp,"samples"),stop,emit,source=source)
        produce(track)
        track.check()
        out=child(tmp,"package")
        run_id=now().strftime('%Y%m%d-%H%M%S-')+uuid.uuid4().hex[:8]
        asyncio.run(compile_evidence(track,out,topics,run_id=run_id))
        emit("正在校验每张原画面和逐条截图…")
        info,pages,records=validate_bundle(out)
        track.check()
        refresh_ocr(root,topics,emit,track.check,day=info["day"])
        folder=child(root,"批次")/run_id
        out.rename(folder)
        try:
            accept(root,folder,info,pages,records)
        except Exception:
            # Unindexed evidence may be recovered with --replay. Never erase a completed batch.
            raise Issue("本轮画面已保存，但写入本地索引失败。请检查剩余空间并保留批次文件夹。") from None
        return info

def run(parent,*,source="现场",stop=None,emit=lambda s:None,limit=200,refresh=False,
        back=True,replay_path=None,topics=DEFAULT):
    stop=stop or threading.Event()
    if source not in ("现场","回放","演示","重建","重建演示"):raise Issue("未知的资料来源。")
    parse_topics(topics)
    root=make_library(parent,demo="演示" in source,check_free=not source.startswith("重建"))
    with locked(root):
        if source=="现场":
            from .lines import load_recognizer
            load_recognizer()
            emit("正在确认微信窗口和朋友圈布局…")
            driver=Window(stop,emit)
            driver.max_return=limit
            if (root/"拾录索引.sqlite").is_file():
                from .index import connection
                from contextlib import closing
                import json
                with closing(connection(root)) as db:
                    row=db.execute("SELECT info FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
                    if row:
                        last=json.loads(row[0])
                        if last["source"]=="现场":driver.previous=last["screen"]
            stage_one(root,stop,emit,topics,lambda t:acquire(driver,t,limit,refresh,back),source)
        elif source=="回放":
            stage_one(root,stop,emit,topics,lambda t:replay(t,replay_path),source)
        elif source=="演示":
            from .sample import demo
            for cycle in (0,1):
                emit("使用虚构动态，演示新增和互动变化…")
                stage_one(root,stop,emit,topics,lambda t:demo(t,cycle),source)
        elif source.startswith("重建"):
            from .desktop import check_cancel
            refresh_ocr(root,topics,emit,lambda:check_cancel(stop))
        emit("正在生成可搜索的日览、明细表和结构化文件…")
        info=render(root,topics)
    return root,info

def probe(stop=None):
    win=Window(stop or threading.Event())
    try:win.locate_top()
    except LayoutError:
        if not win.identify_scrolled(win.top_bar()):raise
        win.theme="深色" if sum(win.bg)<3*85 else "浅色"
        return dict(**win.info(),location="middle")
    return dict(**win.info(),location="cover")

