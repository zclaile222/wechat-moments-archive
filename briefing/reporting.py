"""Generate self-contained local reports. Untrusted input is always rendered as text."""
from datetime import datetime
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HTML="今日简报.html"
BOOK="资料明细.xlsx"
NEXT="资料明细-更新版.xlsx"
MAX_HTML=800

QUERY="""SELECT e.*,f.name,f.rel,f.type,prior.interaction AS previous_interaction,prior.body AS previous_body,
         prior.shown AS previous_shown,prior.person AS previous_person,prior.assets AS previous_assets,
         prior.url AS previous_url,prior.note AS previous_note
         FROM entries e JOIN files f ON e.sha=f.hash
         LEFT JOIN entries prior ON prior.series=e.series AND prior.version=e.version-1"""
ORDER=" ORDER BY substr(e.stamp,1,10) DESC,CASE WHEN e.sourceid!='' THEN 0 WHEN e.kind='记录' THEN 1 ELSE 2 END,e.version>1 DESC,e.id DESC"

def diff(row):
    if row["version"]==1:return ""
    delta=[]
    for key,label in [("body","正文"),("person","显示名"),("shown","时间"),("interaction","互动"),
                      ("url","链接"),("assets","附件"),("note","获取范围")]:
        if row[key]!=row["previous_"+key]:delta.append(label)
    return "、".join(delta) or "原记录细节"

def stats(db,st):
    cfg=dict(db.execute("SELECT k,v FROM settings"))
    day=cfg["checked"][:10]
    tally=db.execute("""SELECT count(*),coalesce(sum(case when version=1 then 1 else 0 end),0)
                     FROM entries WHERE substr(stamp,1,10)=?""",(day,)).fetchone()
    counts=db.execute("""SELECT count(*),coalesce(sum(e.stamp LIKE ?),0),coalesce(sum(e.sourceid!=''),0)
                      FROM heads h JOIN entries e ON e.id=h.id""",(day+"%",)).fetchone()
    quality=db.execute("""SELECT count(*) FROM heads h JOIN entries e ON h.id=e.id
                         WHERE e.note LIKE '未识别%' OR e.note LIKE '正文为空%' OR e.body=''""").fetchone()[0]
    visible=db.execute("""SELECT topic,count(*) n FROM heads h JOIN entries e ON e.id=h.id
                         WHERE e.stamp LIKE ? GROUP BY topic ORDER BY n DESC,topic""",(day+"%",)).fetchall()
    srcs=db.execute("SELECT count(*),coalesce(sum(size),0) FROM files").fetchone()
    last=cfg.get("last_input","")
    mtime=int(cfg.get("latest_mtime","0"))
    partial=bool(st.errors or st.waiting)
    if partial:
        headline="本轮有缺口" if st.errors else "文件仍在写入"
        desc=f"{st.errors} 项处理异常，{st.waiting} 项尚未稳定。已保留过往结果。"
    elif cfg["kind"]=="虚构样本":
        headline="演示数据"
        desc="样本为虚构内容，仅用于展示归档、版本和分类效果。"
    elif cfg["kind"]=="本地授权目录":
        if not last:
            headline="等待上游资料"
            desc="目录可访问，尚无成功收录的资料。请检查上游系统是否在持续输出。"
        elif mtime and datetime.now().timestamp()-mtime>86400:
            headline="来源可能过期"
            desc="最近接收文件的修改时间已超过 24 小时。无法据此判断上游是否仍在发布。"
        else:
            headline="目录可访问"
            desc="仅核对指定输入目录。上游是否完整、个人微信是否有新动态均未知。"
    else:
        headline="可见范围已查询"
        desc=f"企业微信自建应用可见的企业与成员发表记录，{cfg.get('range','')}。不覆盖好友私人动态。"
    # Pick a changed source line first, then a spread across the configured topic order.
    order=json.loads(cfg.get("topic_order","[]"))
    focus=[]
    candidates={}
    for r in db.execute(QUERY+" JOIN heads h ON e.id=h.id WHERE e.stamp LIKE ? AND e.topic!='其他' AND e.excerpt!=''"+ORDER,(day+"%",)):
        if not r["person"] or r["kind"] in ("图片区域","视频画面"):continue
        if not focus and r["version"]>1 and r["flags"]:
            focus.append(("有变化",r))
        if "结束或否定" not in r["flags"] and r["topic"] not in candidates:
            candidates[r["topic"]]=r
    for name in order:
        r=candidates.get(name)
        if not r or any(rr["id"]==r["id"] for _,rr in focus):continue
        focus.append((name,r))
        if len(focus)==3:break
    short=[dict(label=k,id=r["id"],person=r["person"],excerpt=r["excerpt"],flags=r["flags"]) for k,r in focus]
    return dict(day=day,stamp=cfg["checked"],mode=cfg["model"],kind=cfg["kind"],interval=int(cfg["interval"]),focus=short,
                headline=headline,desc=desc,last=last,complete=cfg.get("last_complete",""),requested=cfg.get("requested",""),
                fresh=tally[1],updates=tally[0]-tally[1],touched=counts[1],total=counts[0],identified=counts[2],
                categories=list(map(tuple,visible)),count=srcs[0],bytes=srcs[1],errors=st.errors,issues=st.notes,
                pending=st.waiting,ignored=st.skipped,quality=quality,limit=MAX_HTML,
                blocked=partial or headline in ("等待上游资料","来源可能过期"))

def literal(v):
    if not isinstance(v,str):return v
    v=re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\ufffe\uffff]"," ",v)
    return v if len(v)<=32000 else v[:31950]+"…（完整内容见原件）"

def write_sheet(book,title,cols,widths,records,*,freeze="C2",height=52,accent="135B54"):
    sheet=book.create_sheet(title)
    sheet.freeze_panes=freeze
    sheet.sheet_view.showGridLines=False
    sheet.sheet_properties.pageSetUpPr.fitToPage=True
    sheet.page_setup.orientation="landscape"
    sheet.page_setup.fitToWidth=1
    sheet.page_setup.fitToHeight=0
    sheet.sheet_properties.tabColor=accent
    sheet.print_title_rows="1:1"
    assert len(cols)==len(widths)
    for i,width in enumerate(widths,1):sheet.column_dimensions[get_column_letter(i)].width=width
    fonts=[Font(name="Microsoft YaHei",bold=True,color="FFFFFF",size=11),
           Font(name="Microsoft YaHei",color="153133",size=10),Font(name="Microsoft YaHei",color=accent,bold=True,size=10)]
    fills=[PatternFill("solid",fgColor=v) for v in [accent,"F0F6F4","FFFFFF"]]
    align=Alignment(vertical="center",wrap_text=True)
    def add(n,values):
        row=[]
        assert len(values)==len(cols)
        for i,v in enumerate(values):
            c=WriteOnlyCell(sheet,value=literal(v))
            if isinstance(v,str):c.data_type="s"
            c.alignment=align
            c.font=fonts[0] if n==1 else fonts[2 if i==0 else 1]
            c.fill=fills[0] if n==1 else fills[1+n%2]
            row.append(c)
        sheet.row_dimensions[n].height=29 if n==1 else height
        sheet.append(row)
    add(1,cols)
    n=1
    for n,rec in enumerate(records,2):
        if n>1048576:raise ValueError("Excel 行数超过限制")
        add(n,rec)
    sheet.auto_filter.ref=f"A1:{get_column_letter(len(cols))}{n}"

def metrics(data):
    d=data
    info=[
        ("报告日期",d["day"],"按本机入库日期归组，保留来源中的原始发布时间"),
        ("数据来源",d["kind"],d["desc"]),
        ("来源状态",d["headline"],"本表生成时的快照。最新状态请查看今日简报。"),
        ("本表核对时间",d["stamp"],"目录扫描或授权接口查询完成时间"),
        ("最近完整处理",d["complete"] or "尚无","仅代表本轮来源未报告处理异常"),
        ("最近资料入库",d["last"] or "尚无","重复文件不计为新资料"),
        ("今日新增记录",d["fresh"],"含表格行、图片区域、文本段及视频采样。不能据此判断动态总数"),
        ("今日版本更新",d["updates"],"按相同来源 ID 的内容或互动变化计次"),
        ("当前记录",d["total"],f"其中 {d['identified']} 条具有来源 ID，其余只按原件位置追溯"),
        ("原件数量",d["count"],"SHA256 去重并保留原件，原件目录中的路径相对于资料库根目录"),
        ("分类方式",d["mode"],"分类仅为主题候选，摘录直接取自原文或 OCR。未做自动决策"),
        ("范围缺口",d["errors"]+d["pending"],f"当前有 {d['errors']} 项异常、{d['pending']} 项等待写入、{d['ignored']} 项跳过"),
        ("文字缺口",d["quality"],"未取得文字、未识别表头或没有映射正文的当前记录数"),
    ]
    for topic,count in d["categories"]:info.append((topic,count,"今日新收或更新至今的主题记录数"))
    for item in d["focus"]:info.append((item["label"],item["person"],item["excerpt"]+f"  [#{item['id']}]"))
    return info

def xl(db,data,dest):
    book=Workbook(write_only=True)
    write_sheet(book,"今日概览",["项目","结果","口径与说明"],[24,35,81],metrics(data),freeze="B2",height=40)
    cols=["编号","主题候选","显示名或成员","来源时间原文","内容摘录","变化字段","互动原文或汇总","备注提示","记录类型",
          "来源 ID","版本","来源文件","位置","本机入库时间","正文或 OCR","网址原文","证据相对路径","附件相对路径","归类依据","获取范围与缺口"]
    widths=[10,18,22,24,51,19,36,23,16,23,9,29,26,27,62,40,43,42,17,38]
    def table(query,args=()):
        for row in db.execute(query,args):
            yield [row["id"],row["topic"],row["person"],row["shown"],row["excerpt"],diff(row),row["interaction"],
                   row["flags"],row["kind"],row["sourceid"],row["version"],row["name"],row["loc"],row["stamp"],
                   row["body"],row["url"],row["rel"],row["assets"],row["method"],row["note"]]
    heads=QUERY+" JOIN heads h ON h.id=e.id"
    write_sheet(book,"今日收录",cols,widths,table(heads+" WHERE e.stamp LIKE ?"+ORDER,(data["day"]+"%",)),height=69)
    write_sheet(book,"全部当前",cols,widths,table(heads+ORDER),height=69)
    write_sheet(book,"版本记录",cols,widths,table(QUERY+" WHERE e.series IN (SELECT series FROM entries WHERE version>1) ORDER BY e.series,e.version"),accent="475572",height=69)
    write_sheet(book,"原件目录",["最初文件名","类型","字节","状态","首次导入","相对路径","SHA256"],
                [34,12,17,40,29,44,69],db.execute("SELECT name,type,size,state,imported,rel,hash FROM files ORDER BY imported DESC"),
                height=44,accent="475572")
    write_sheet(book,"处理记录",["完成时间","数据源","新增","更新","异常","本轮完整","本轮问题（最多 30 项）"],
                [29,25,11,11,10,13,65],
                ([r["stamp"],r["kind"],r["fresh"],r["updates"],r["errors"],"是" if r["complete"] else "否",
                  "\n".join(" · ".join(t) for t in json.loads(r["details"])["notes"])]
                 for r in db.execute("SELECT * FROM runs ORDER BY id DESC")),height=42,accent="A1542B")
    book.save(dest)

def html(db,data,dest):
    records=[]
    for row in db.execute(QUERY+" JOIN heads h ON h.id=e.id"+ORDER+" LIMIT ?",(MAX_HTML,)):
        record={k:row[k] for k in ("id","stamp","kind","name","rel","person","shown","topic","excerpt","method","flags","loc","note","version","type")}
        for k,n in (("body",2000),("interaction",480),("previous_interaction",480),("previous_body",480),("url",400),("assets",1800)):
            value=row[k] or ""
            record[k]=value[:n]+("…（详细内容见原件）" if len(value)>n else "")
        record["diff"]=diff(row)
        records.append(record)
    data["records"]=records
    content=json.dumps(data,ensure_ascii=False,separators=(",",":")).replace("&","\\u0026").replace("<","\\u003c").replace(">","\\u003e")
    template=Path(__file__).with_name("page.html").read_text(encoding="utf-8")
    code=template.split("<script>",1)[1].split("</script>",1)[0]
    csp="sha256-"+base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
    dest.write_text(template.replace("__SCRIPT_HASH__",csp).replace("__BRIEF_JSON__",content),
                    encoding="utf-8",newline="\n")

def staging(root,ext):
    with tempfile.NamedTemporaryFile(dir=root,suffix=ext,delete=False) as f:
        return Path(f.name)

def render(db,root,st,refresh):
    data=stats(db,st)
    data["excel_ok"]=True
    data["book"]=BOOK
    if refresh:
        tmp=staging(root,".xlsx")
        try:
            xl(db,data,tmp)
            try:
                os.replace(tmp,root/BOOK)
                (root/NEXT).unlink(missing_ok=True)
            except PermissionError:
                if not tmp.exists():
                    data["excel_ok"]=True
                else:
                    os.replace(tmp,root/NEXT)
                    data["book"]=NEXT
                    data["excel_ok"]=False
        except Exception:
            data["excel_ok"]=False
            data["book"]=""
        finally:
            tmp.unlink(missing_ok=True)
    tmp=staging(root,".html")
    try:
        html(db,data,tmp)
        os.replace(tmp,root/HTML)
    finally:tmp.unlink(missing_ok=True)
    return {k:data[k] for k in ("excel_ok","book","total","headline","touched","quality","blocked","last")}

