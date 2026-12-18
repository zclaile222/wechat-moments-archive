"""Upgrade OCR records from verified local pixels, without recapturing or re-dating."""
from contextlib import closing
import json
import re
import uuid
from PIL import Image
from briefing.topics import Matcher
from . import vision as v
from .files import Issue,child,digest,plain,safe_rel
from .index import compact,connection
from .evidence import visual_hash

def _preview(root,folder,stem,n,pic,existing):
    # Reuse the exact original preview whenever possible. Never replace a file
    # in a previously archived batch, including a conflicting user file.
    signature=visual_hash(pic)
    if existing and existing.get('hash')==signature:
        path=safe_rel(root,existing['src'])
        if path.is_file() and plain(path) and digest(path)==existing['sha256']:
            return existing
    directory=child(folder,'媒体预览')
    tmp=directory/('.'+uuid.uuid4().hex+'.png')
    try:
        pic.save(tmp,compress_level=3)
        sha=digest(tmp)
        for slot in (n,100+n,200+n):
            dest=directory/f'{stem}-{slot:02}.png'
            if dest.exists():
                if not dest.is_file() or not plain(dest) or digest(dest)!=sha:continue
            else:tmp.rename(dest)
            return dict(src=dest.relative_to(root).as_posix(),sha256=sha,hash=signature)
        raise Issue("已有同名媒体文件，无法安全补齐预览。")
    finally:tmp.unlink(missing_ok=True)

def _revise(root,r,info,model,check):
    run=r['run']
    if not re.fullmatch(r'\d{8}-\d{6}-[a-f0-9]{8}',run) or r['src']!=f"批次/{run}/逐条画面/{r['localNo']:04}.png":
        raise Issue("原记录位置不正确，未更新文字索引。")
    path=safe_rel(root,r['src'])
    if not path.is_file() or not plain(path) or digest(path)!=r['hash']:
        raise Issue("逐条画面缺失或校验不通过，未更改文字索引。请保留原资料目录。")
    with Image.open(path) as img:
        if img.width!=v.WIDTH or img.height!=r['end']-r['top']:
            raise Issue("逐条画面尺寸与存档不符，未更改文字索引。")
        raw=img.convert('RGB')
    im=v.standardize(raw,raw.height,info['screen'].get('background'))
    foot=r['foot']-r['top']
    top=r.get('avatarTop',min(20,r['top']))
    if not 0<=top<foot<=im.height:raise Issue("逐条画面边界异常。")
    updated=v.read_content(im,top,foot,raw,check)
    fresh=model.analyze(updated['body'])
    if fresh.flags and fresh.flags!='无可分类文字':updated['flags'].append(fresh.flags)
    for flag in r['flags']:
        if '时间待核' in flag or flag in ('归期参考前一轮','媒体画面变化，已结合相邻动态匹配'):
            updated['flags'].append(flag)
    previews=[]
    bounds=v.layout(im,top,foot)[1]
    for n,box in enumerate(bounds,1):
        check()
        existing=r['previews'][n-1] if n<=len(r['previews']) else None
        previews.append(_preview(root,path.parent.parent,path.stem,n,raw.crop(box),existing))
    video=r['videoHint']
    if len(bounds)==1 and not video:
        ring,play,bg=v.video_check(raw.crop(bounds[0]))
        if ring>=.35 and play>=.94 and bg<.08:video='播放图标'
    # Retain original links and counts in case an alternate layout is ambiguous.
    if len(previews)<len(r['previews']):
        previews=r['previews']
        updated['flags'].append('媒体范围请看原画面')
    updated.update(previews=previews,media=bool(previews),videoHint=video,avatarTop=top,
                   textLines=len(updated['body'].splitlines()),topic=fresh.topic,
                   method=fresh.method,excerpt=fresh.excerpt)
    return {**r,**updated}

def refresh_ocr(root,topics,emit,check,day=None):
    """Called under the library lock. Migrate once, in one SQLite transaction."""
    if not (root/'拾录索引.sqlite').is_file():return 0
    with closing(connection(root)) as db,db:
        sql="SELECT items.id,items.record,runs.info FROM items JOIN runs ON runs.id=items.last"
        args=()
        if day:
            sql+=" WHERE items.day=?"
            args=(day,)
        pending=[]
        for row in db.execute(sql+" ORDER BY items.id",args):
            rec=json.loads(row['record'])
            if rec.get('ocrRevision',0)<v.OCR_REVISION:pending.append((row,rec))
        if not pending:return 0
        model=Matcher(topics)
        db.execute("CREATE TABLE IF NOT EXISTS ocr_backup_1(id INTEGER PRIMARY KEY,record TEXT NOT NULL)")
        for i,(row,rec) in enumerate(pending,1):
            check()
            emit(f"正在用已保存画面校正昵称、配文和互动　{i} / {len(pending)}")
            updated=_revise(root,rec,json.loads(row['info']),model,check)
            db.execute("INSERT OR IGNORE INTO ocr_backup_1 VALUES(?,?)",(row['id'],row['record']))
            db.execute("UPDATE items SET record=? WHERE id=?",(compact(updated),row['id']))
        check()
        return len(pending)

