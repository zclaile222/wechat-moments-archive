"""Local-only HTML, Excel and structured data. Treat all recognized text as inert input."""
import base64
import hashlib
from pathlib import Path
from datetime import datetime
from collections import Counter
import os
import re
import uuid
from openpyxl import Workbook
from briefing.reporting import write_sheet
from .files import atomic,save,read,Issue,MARKER,SCHEMA,plain
from .vision import OCR_REVISION
from .index import snapshot,compact

HTML="朋友圈日览.html"
BOOK="朋友圈明细.xlsx"
BACKUP="朋友圈明细-更新版.xlsx"
DATA="可检索正文.json"
LIMIT=5000

def needs_upgrade(root):
    """Recognize our own legacy export without loading a large report on the UI thread."""
    try:
        if not all(p.is_file() and plain(p) for p in (root/MARKER,root/DATA,root/"拾录索引.sqlite")):return False
        if (root/MARKER).read_text('utf8')!=SCHEMA:return False
        with (root/DATA).open(encoding='utf8') as f:
            prefix=f.read(180)
        if not prefix.startswith('{"schema":"ShiluDaily/1",'):return False
        n=re.match(r'\{"schema":"ShiluDaily/1","ocrRevision":(\d+),',prefix)
        return int(n[1])<OCR_REVISION if n else prefix.startswith('{"schema":"ShiluDaily/1","info":')
    except (OSError,UnicodeError):return False

def group(r):
    return '日期待核' if r['group']!='today' else '按界面归日'
def write_book(data,tmp):
    book=Workbook(write_only=True)
    i=data['info']
    day=data["day"]
    records=data["records"]
    today=[r for r in records if r['day']==day and r['group']=='today']
    doubtful=[r for r in records if r['day']==day and r['group']!='today']
    media=[r for r in records if r['previews'] or r['media']]
    info=[
        ("采集日期",day,"按电脑本地采集日期归档。微信显示的相对时间不代表确切发布时间。"),
        ("资料来源",i['source'],"仅包含选择的来源。" + ("本报告为虚构数据。" if i['source']=='演示' else "未查询个人微信后台。")),
        ("本轮范围",i['status'],i['reason']),("采集时段",i['start'][11:19]+' 至 '+i['finish'][11:19],f"查看 {i['screens']} 屏，保留 {i['pages']} 张。"),
        ("当日可见",len(today),"所选日期累计去重，含先前各轮记录，按首次确认日期归组。"),
        ("当日日期待核",len(doubtful),"相对时间可能跨日或时间识别不足，未计入当日可见。"),
        ("本轮新增",i["new"],"含日期待核项。使用可见信息近似匹配，图文变化或识别误差可能导致重复。"),
        ("可见互动变化",i["updated"],"以这两次识别到的互动文字差异为准，不能确定所有互动。"),
        ("本轮重复",i["repeats"],"同一轮内按画面位置合并重叠，跨轮采用显示名、头像、文本、媒体和时间范围综合匹配。"),
        ("当日媒体预览",sum(len(r['previews']) for r in today),"保存的是可见区域，未自动打开相册、播放或下载其他媒体。"),
        ("当日有播放图标",sum(r['videoHint']=='播放图标' for r in today),"播放标志是视频线索，不代表本地已有视频文件。"),
        ("当日有互动",sum(r['reactions'] for r in today),"仅包括可见互动区域，未展开隐藏内容。"),
        ("全部记录",len(records),"记录号仅在本资料库使用。文件路径相对于资料库根目录。"),
        ("归类方式",data['mode'],"主题基于可见配文，暂未分类的动态归为其他。截图和原始画面可供核对。"),
        ("待核对事项",len(i["warnings"])," / ".join(i["warnings"]) or "本轮没有其他提示。识别文字和表情可能有误。")
    ]
    info.append(("配文识别",sum(bool(r["body"]) for r in today),"配文、图中文字与互动分别识别。表情和折叠内容以日览中的配文原图、逐条画面为准。"))
    for k,n in Counter(r["topic"] for r in today).most_common():
        example=next((r for r in today if r["topic"]==k and r["body"]),None)
        note=("摘录  #"+str(example["id"])+"   "+example["person"]+"   "+example["excerpt"][:100]) if example else "无可见配文，详见逐条画面"
        info.append((k,n,note))
    write_sheet(book,"概览",["项目","结果","范围与说明"],[24,33,86],info,freeze="B2",height=41)
    cols=["编号","采集日期","显示名 OCR","微信显示时间","可见配文 OCR","主题候选","可见互动 OCR","图片内文字 OCR","日期判断","核对提示",
          "媒体数","视频线索","互动更新次数","最近一次变更前的互动","附加信息 OCR","采集时刻","逐条画面","原画面","画面 SHA-256"]
    widths=[10,16,25,20,65,18,42,46,16,30,10,20,15,35,26,29,46,56,68]
    def tab(items):
        for r in items:
            yield [r['id'],r['day'],r['person'],r['shown'],r['body'],r['topic'],r['interaction'],r['mediaText'],
                   group(r),'、'.join(r['flags']),len(r['previews']),r['videoHint'],r['changes'],r.get('previousInteraction',''),
                   r['extra'],r['at'],r['src'],'\n'.join(z['src'] for z in r['frames']),r['hash']]
    for title,items,accent in [("当日可见",today,"146655"),("日期待核",doubtful,"915825"),("全部记录",records,"354D67")]:
        write_sheet(book,title,cols,widths,tab(items),height=78,accent=accent)
    write_sheet(book,"媒体索引",["编号","日期","显示名","显示时间","类型提示","预览文件","图中文字 OCR","逐条画面"],
                [10,17,28,19,22,50,52,49],
                ([r["id"],r["day"],r['person'],r['shown'],r['videoHint'] or '可见缩略图',
                  '\n'.join(x['src'] for x in r['previews']) or '详见逐条画面',r['mediaText'],r['src']] for r in media),
                height=80,accent='495B88')
    write_sheet(book,"采集记录",["日期","开始","结束","来源","刷新动作","观察屏数","本轮记录","新增","互动变化","重复","停止原因","提示","存档目录"],
        [17,14,14,14,12,12,12,10,13,10,49,55,40],
        ([j["day"],j["start"][11:19],j["finish"][11:19],j['source'],'已发送' if j['refreshed'] else '无',
          j['screens'],j['count'],j['new'],j['updated'],j['repeats'],j['reason'],' / '.join(j['warnings']),j['folder']] for j in data['runs']),
        height=52,accent='475B62')
    book.save(tmp)

def make_html(data):
    template=Path(__file__).with_name("page.html").read_text('utf8')
    code=template.split('<script>',1)[1].split('</script>',1)[0]
    h=base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
    slim={k:data[k] for k in ('info','day','generated','book','mode','limit','total')}
    slim['days']=sorted(set(r['day'] for r in data['runs']),reverse=True)
    slim['runs']=data['runs'][:60]
    slim['records']=[{k:v for k,v in r.items() if k not in ('avatarHash','avatar','hash','clockScreen','mediaDetails','first','photoBands','localNo')} for r in data['records'][:LIMIT]]
    payload=compact(slim).replace('&','\\u0026').replace('<','\\u003c').replace('>','\\u003e')
    return template.replace('__HASH__',h).replace('__CONTENT__',payload)

def render(root,topics):
    source=snapshot(root,topics)
    data=dict(schema=source.pop('schema'),ocrRevision=OCR_REVISION,**source)
    info=data['info']
    data['total']=len(data['records'])
    data['limit']=LIMIT
    tmp=root/('.'+uuid.uuid4().hex+'.xlsx')
    data['book']=''
    try:
        write_book(data,tmp)
        try:
            os.replace(tmp,root/BOOK)
            data['book']=BOOK
        except PermissionError:
            try:
                os.replace(tmp,root/BACKUP)
                data['book']=BACKUP
            except PermissionError:pass
    finally:tmp.unlink(missing_ok=True)
    save(root/DATA,data)
    atomic(root/HTML,make_html(data))
    current=[r for r in data['records'] if r['day']==data['day']]
    confirmed=[r for r in current if r['group']=='today']
    return dict(**info,book=data['book'],mode=data['mode'],total=len(data["records"]),today=len(confirmed),pending=len(current)-len(confirmed),
                photos=sum(len(r['previews']) for r in confirmed),videos=sum(r['videoHint']=='播放图标' for r in confirmed))

