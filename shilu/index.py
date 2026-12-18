"""Transactional history, conservative one-to-one per-day matching and offline search."""
from contextlib import closing
import hashlib,json,re,sqlite3,unicodedata
from datetime import datetime
from .files import Issue,read,save,child,plain,safe_rel,digest,now
from briefing.topics import Matcher

def canonical(s):return re.sub(r'\s+','',unicodedata.normalize('NFKC',s or '')).casefold()

def connection(root):
    dest=root/"拾录索引.sqlite"
    if dest.exists() and not plain(dest):raise Issue("索引文件指向异常。")
    db=sqlite3.connect(dest,timeout=4)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, day TEXT NOT NULL, start TEXT, info TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY,day TEXT NOT NULL,first TEXT NOT NULL,last TEXT NOT NULL,changes INTEGER NOT NULL,record TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS revisions(id INTEGER PRIMARY KEY,item INTEGER REFERENCES items,run TEXT REFERENCES runs,action TEXT,detail TEXT);
        CREATE INDEX IF NOT EXISTS item_day ON items(day);
        CREATE INDEX IF NOT EXISTS run_day ON runs(day);
        CREATE INDEX IF NOT EXISTS item_rev ON revisions(item,run);
    """)
    return db

def time_range(r):
    s=r.get("shown","")
    t=datetime.fromisoformat(r['at']).timestamp()
    if s in ('刚刚','刚才'):return t-100,t+30
    m=re.fullmatch(r'(\d+)(?:个)?(小时|分钟|秒)前',s)
    if not m:return None
    seconds={'小时':3600,'分钟':60,'秒':1}[m[2]]
    n=int(m[1])
    return t-seconds*(n+1)-120,t-seconds*n+120

def apart(x,y):
    try:return (int(x,16)^int(y,16)).bit_count()
    except (ValueError,TypeError):return 999

def match_score(old,new):
    # A repeat must have the same name, avatar and content. Never group by nickname only.
    if old['hash']==new['hash']:return 100
    if canonical(old['person'])!=canonical(new['person']):return -1
    if not new['person'] and old['avatarHash']!=new['avatarHash']:return -1
    if apart(old['avatar'],new['avatar'])>10:return -1
    text=canonical(new['body'])
    if canonical(old['body'])!=text:return -1
    a,b=old['previews'],new['previews']
    if len(a)!=len(b) or old['media']!=new['media']:return -1
    pa,pb=time_range(old),time_range(new)
    if pa and pb and (pa[1]<pb[0] or pb[1]<pa[0]):return -1
    same=bool(a and all(apart(x['hash'],y['hash'])<=14 for x,y in zip(a,b)))
    if a and not same and not (len(text)>=6 and (old['videoHint'] or new['videoHint'])):return -1
    if not same and not text:return -1
    if not (pa and pb) and not same and len(text)<10:return -1
    if len(text)<=3 and not a and not (pa and pb and old['avatarHash']==new['avatarHash']):return -1
    return 80 if same else 60 if not a else 50

def moving_pair(old,new):
    # Moving covers are not stable image fingerprints. Do not use this condition on its own.
    if not (old.get("videoHint") and new.get("videoHint") and old["media"] and new["media"]):return False
    if len(old["previews"])!=1 or len(new["previews"])!=1:return False
    if not new["person"] or old["avatarHash"]!=new["avatarHash"]:return False
    if canonical(old["person"])!=canonical(new["person"]) or canonical(old["body"])!=canonical(new["body"]):return False
    a,b=time_range(old),time_range(new)
    return bool(a and b and max(a[0],b[0])<=min(a[1],b[1]))

def context_matches(candidates,records):
    """Require unique stable flanking posts at the same distances in one earlier batch.
    Never use the relative order alone, or infer matches beyond either anchor.
    """
    strong={}
    reverse={}
    uncertain={}
    for ordinal,item in enumerate(records):
        pool=candidates.get(canonical(item["person"]),{})
        options=[(key,r) for key,r in pool.items() if match_score(r,item)>=60]
        for key,r in options:reverse[key]=reverse.get(key,0)+1
        if len(options)==1:strong[ordinal]=options[0]
        if not options and item.get("videoHint"):
            moves=[(key,r) for key,r in pool.items() if moving_pair(r,item)]
            if len(moves)==1:uncertain[ordinal]=moves[0]
    result={}
    for i,(key,old) in uncertain.items():
        if key in reverse:continue
        def flank(direction):
            for distance in range(1,5):
                j=i+direction*distance
                if j not in strong:continue
                k,ref=strong[j]
                if reverse[k]!=1:continue
                return ref["run"]==old["run"] and ref["position"]-old["position"]==j-i
            return False
        if flank(-1) and flank(1):result[i]=key
    return result

def compact(obj):return json.dumps(obj,ensure_ascii=False,separators=(',',':'))
def qualify(record,folder,manifest):
    r=dict(record)
    r["src"]=folder+"/"+r["src"]
    r["previews"]=[{**p,"src":folder+"/"+p["src"]} for p in r["previews"]]
    r['frames']=[dict(number=i,src=folder+"/"+manifest[i-1]['src']) for i in dict.fromkeys(r["pages"]+r["motionPages"])]
    return r

def accept(root,bundle,info,pages,records):
    rel=bundle.relative_to(root).as_posix()
    run,day=info["run"],info["day"]
    counts=dict(new=0,updated=0,repeats=0)
    with closing(connection(root)) as db,db:
        if db.execute("SELECT 1 FROM runs WHERE id=?",(run,)).fetchone():raise Issue("本轮标识重复。")
        db.execute("INSERT INTO runs VALUES(?,?,?,?)",(run,day,info['start'],compact(info)))
        candidates={}
        for row in db.execute("SELECT id,record FROM items WHERE day=? ORDER BY id",(day,)):
            rec=json.loads(row['record'])
            candidates.setdefault(canonical(rec['person']),{})[row['id']]=rec
        neighbors=context_matches(candidates,records)
        for ordinal,record in enumerate(records):
            item=qualify(record,rel,pages)
            item["position"]=ordinal
            item["day"]=day
            item['localNo']=item['id']
            may=candidates.get(canonical(item['person']),{})
            choices=[(match_score(r,item),-abs(r["position"]-ordinal),id) for id,r in may.items()]
            if ordinal in neighbors and neighbors[ordinal] in may and max(choices)[0]<0:
                choices.append((45,0,neighbors[ordinal]))
                item['flags']=list(item['flags'])+['媒体画面变化，已结合相邻动态匹配']
            if choices and max(choices)[0]>=0:
                key=max(choices)[-1]
                prev=may.pop(key)
                changed=canonical(prev.get('interaction'))!=canonical(item.get('interaction'))
                action='updated' if changed else 'repeats'
                if prev['group']=='today' and item['group']!='today':
                    item['group']='today'
                    item['flags']=[f for f in item['flags'] if '时间待核' not in f]+['归期参考前一轮']
                if changed:
                    item['previousInteraction']=prev.get('interaction','')
                elif 'previousInteraction' in prev:
                    item['previousInteraction']=prev['previousInteraction']
            else:
                action='new'
                key=db.execute("INSERT INTO items(day,first,last,changes,record) VALUES(?,?,?,0,?)",
                    (day,run,run,'{}')).lastrowid
            item['id']=key
            item['action']=action
            counts[action]+=1
            db.execute("UPDATE items SET last=?, changes=changes+?,record=? WHERE id=?",
                       (run,int(action=='updated'),compact(item),key))
            # Keep just the lookup path. Each immutable batch owns the original data.
            db.execute("INSERT INTO revisions(item,run,action,detail) VALUES (?,?,?,?)",
                       (key,run,action,compact(dict(folder=rel,local=item['localNo'],at=item['at']))))
        info.update(counts)
        info["folder"]=rel
        info['checked']=now().isoformat(timespec='seconds')
        db.execute("UPDATE runs SET info=? WHERE id=?",(compact(info),run))
    return info

def snapshot(root,topics):
    with closing(connection(root)) as db:
        runs=[json.loads(r[0]) for r in db.execute("SELECT info FROM runs ORDER BY rowid DESC")]
        if not runs:raise Issue("当前资料库还没有可重建的采集结果。")
        order={r['run']:i for i,r in enumerate(runs)}
        latest=runs[0]
        records=[]
        reclass=Matcher(topics)
        for row in db.execute("SELECT id,first,last,changes,record FROM items"):
            record=json.loads(row['record'])
            if record['id']!=row['id']:raise Issue("资料库索引不一致，无法生成简报。")
            analysis=reclass.analyze(record['body'])
            record.update(topic=analysis.topic,excerpt=analysis.excerpt,method=analysis.method,
                          first=row['first'],last=row['last'],changes=row['changes'],
                          inLatest=row['last']==latest['run'])
            records.append(record)
        records.sort(key=lambda q:(-int(q["day"].replace('-','')),order[q['last']],q['position']))
    return dict(schema='ShiluDaily/1',info=latest,day=latest['day'],generated=now().isoformat(timespec='seconds'),
                records=records,runs=runs,mode=reclass.mode)

def validate_bundle(folder):
    info=read(folder/'采集信息.json')
    pages=read(folder/'原画面索引.json')
    records=read(folder/'逐条识别.json')
    if len(records)!=info['count'] or len(pages)!=info['pages']:raise Issue("保存数量与清单不一致。")
    for i,p in enumerate(pages):
        if i and (p['top']>pages[i-1]['end'] or p['top']<=pages[i-1]['top']):raise Issue("存档画面不连续。")
    for p in pages+records+[m for r in records for m in r['previews']]:
        f=safe_rel(folder,p['src'])
        if not f.is_file() or not plain(f) or digest(f)!=(p.get('sha256') or p.get('hash')):
            raise Issue("原画面校验未通过。")
    for r in records:
        if not r['pages'] or any(i<1 or i>len(pages) for i in r['pages']):raise Issue("画面证据编号不正确。")
    return info,pages,records

