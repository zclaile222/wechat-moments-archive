"""Read-only client for the WeCom customer Moments API (not personal WeChat)."""
import hashlib
import http.client
import json
import ssl
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode

from .inputs import Unit,InputProblem

HOST="qyapi.weixin.qq.com"
ROUTES={"gettoken","externalcontact/get_moment_list","externalcontact/get_moment_task",
        "externalcontact/get_moment_comments","media/get"}
TZ=timezone(timedelta(hours=8))
DAY=86400

class RemoteError(InputProblem):
    def __init__(self,message,code=None):
        super().__init__(message)
        self.code=code
        self.pause=code in {40001,40013,40014,40096,41001,42001,45009,48002,60020}

def exchange(route,params,data):
    """No redirects, proxy inheritance, third-party hosts, arbitrary verbs or URL logging."""
    if route not in ROUTES:raise ValueError("只允许固定的企业微信读取接口")
    conn=None
    try:
        ctx=ssl.create_default_context()
        ctx.minimum_version=ssl.TLSVersion.TLSv1_2
        conn=http.client.HTTPSConnection(HOST,timeout=18,context=ctx)
        body=json.dumps(data,ensure_ascii=False).encode("utf-8") if data is not None else None
        path="/cgi-bin/"+route+"?"+urlencode(params)
        conn.request("GET" if body is None else "POST",path,body,{"Content-Type":"application/json"})
        response=conn.getresponse()
        if response.status!=200:
            raise RemoteError(f"企业微信返回 HTTP {response.status}，未跟随重定向")
        limit=(128 if route=="media/get" else 12)*1024*1024
        raw=response.read(limit+1)
        if len(raw)>limit:raise RemoteError("单个企业微信响应超过大小限制")
        if route=="media/get" and not raw.lstrip().startswith(b"{"):
            if not raw:raise RemoteError("企业微信素材为空")
            return raw
        parsed=json.loads(raw)
        if not isinstance(parsed,dict):raise RemoteError("企业微信响应格式异常")
        return parsed
    except RemoteError:raise
    except Exception:
        raise RemoteError("无法读取企业微信，请检查网络、系统时间、企业可信 IP 和授权范围") from None
    finally:
        if conn:conn.close()

def safe_code(result):
    if not isinstance(result,dict) or type(result.get("errcode")) is not int:
        raise RemoteError("未获得有效的企业微信应答")
    code=result["errcode"]
    if code:
        reason={40013:"企业 ID 无效",40014:"访问凭据无效",40001:"应用凭据无效",40096:"凭据无效",
                42001:"访问凭据过期",48002:"应用无权限",60020:"企业未允许当前出口 IP",
                45009:"调用频率受限",41001:"缺少访问凭据"}.get(code,"请核对客户联系权限、应用可见范围与企业可信 IP")
        raise RemoteError(f"企业微信错误 {code} · {reason}",code)

def as_list(obj,key):
    val=obj.get(key)
    if not isinstance(val,list) or any(not isinstance(v,dict) for v in val):
        raise RemoteError(f"响应缺少有效的 {key} 列表")
    return val

def evidence_digest(data):
    return hashlib.sha256(data.encode("utf-8")).hexdigest()

class Client:
    def __init__(self,corp,secret,*,interactions=True,media=True,transport=exchange):
        if not corp.strip() or not secret.strip():
            raise RemoteError("需在客户机输入获授权的企业 ID 和自建应用 Secret")
        self.corp=corp.strip()
        self.secret=secret.strip()
        self.token=""
        self.deadline=0
        self.fetch_interactions=interactions
        self.fetch_media=media
        self.transport=transport
        self.calls=0
        self.check=lambda:None

    @property
    def identity(self):
        return "wecom-"+evidence_digest(self.corp)

    def fetch(self,route,params,data):
        self.check()
        self.calls+=1
        if self.calls>3000:
            raise RemoteError("本轮达到请求上限，保留原进度，请缩小授权范围或首轮天数")
        try:
            return self.transport(route,params,data)
        except RemoteError:raise
        except Exception:raise RemoteError("企业微信通讯中断") from None

    def access(self):
        if self.token and time.monotonic()<self.deadline:return self.token
        info=self.fetch("gettoken",{"corpid":self.corp,"corpsecret":self.secret},None)
        safe_code(info)
        if not isinstance(info.get("access_token"),str) or not info["access_token"]:
            raise RemoteError("企业微信未返回访问凭据")
        self.token=info["access_token"]
        self.deadline=time.monotonic()+max(0,int(info.get("expires_in",7200))-120)
        return self.token

    def call(self,route,body):
        for retry in range(2):
            token=self.access()
            if route=="media/get":
                value=self.fetch(route,{"access_token":token,"media_id":body["media_id"]},None)
                if isinstance(value,bytes):return value
            else:value=self.fetch("externalcontact/"+route,{"access_token":token},body)
            try:safe_code(value)
            except RemoteError as e:
                if retry==0 and e.code in {40014,42001}:
                    self.token=""
                    continue
                raise
            if route=="media/get":raise RemoteError("素材未取得可读媒体")
            return value

    def pages(self,api,body,key):
        visited=set()
        request=dict(body)
        while True:
            result=self.call(api,request)
            yield from as_list(result,key)
            cursor=result.get("next_cursor")
            if not cursor:return
            if not isinstance(cursor,str) or cursor in visited:raise RemoteError("分页游标异常，未确认读完")
            visited.add(cursor)
            request={**body,"cursor":cursor}

    def moments(self,begin,end):
        seen=set()
        start=begin
        while start<end:
            until=min(end,start+29*DAY)
            for row in self.pages("get_moment_list",
                                  {"start_time":start,"end_time":until,"filter_type":2,"limit":20},"moment_list"):
                mid=row.get("moment_id")
                if not isinstance(mid,str) or not mid:raise RemoteError("企业微信缺少动态 ID")
                if mid in seen:continue
                seen.add(mid)
                yield row
            if until>=end:return
            start=until-1

    def activity(self,row):
        mid=row["moment_id"]
        if row.get("create_type")==0:
            senders={item["userid"] for item in self.pages("get_moment_task",{"moment_id":mid,"limit":500},"task_list")
                     if item.get("publish_status")==1 and item.get("userid")}
        else:
            if not row.get("creator"):raise RemoteError("缺少成员 ID，未能取得互动")
            senders={row["creator"]}
        result=[]
        for sender in sorted(senders):
            data=self.call("get_moment_comments",{"moment_id":mid,"userid":sender})
            if "comment_list" not in data and "like_list" not in data:
                raise RemoteError("未返回互动明细，不能推断为零")
            clean={"userid":sender}
            for k in ("like_list","comment_list"):
                if k not in data:
                    clean[k]=None
                else:
                    events=[{key:v.get(key) for key in ("external_userid","userid","create_time") if key in v} for v in as_list(data,k)]
                    clean[k]=sorted(events,key=lambda x:json.dumps(x,sort_keys=True))
            result.append(clean)
        return result

    def assemble(self,row,asset):
        """Retain attributable fields only. Never persist a token, cursor, or secret."""
        def obj(k):
            value=row.get(k)
            return value if isinstance(value,dict) else {}
        created=row.get("create_time")
        if not isinstance(created,int) or created<=0:raise RemoteError("缺少有效的创建时间")
        media=[]
        for pic in row.get("image") or []:
            if isinstance(pic,dict):media.append(("图片",pic.get("media_id")))
        if obj("video"):
            media.append(("视频",obj("video").get("media_id")))
            if obj("video").get("thumb_media_id"):media.append(("封面",obj("video")["thumb_media_id"]))
        files=[]
        errors=[]
        for role,mid in media:
            if not mid:
                errors.append("缺少素材标识")
                continue
            entry={"type":role,"media_ref":evidence_digest(str(mid))}
            if self.fetch_media:
                try:entry["file"]=asset(str(mid),role)
                except InputProblem as e:
                    if isinstance(e,RemoteError) and e.pause:raise
                    errors.append(str(e))
            files.append(entry)
        stats=[]
        summary="未请求互动"
        if self.fetch_interactions:
            try:
                stats=self.activity(row)
                if not stats:
                    summary="未取得已发表成员"
                else:
                    def amount(key):
                        if any(s[key] is None for s in stats):return "未返回"
                        return str(sum(len(s[key]) for s in stats))
                    summary=f"点赞 {amount('like_list')} · 评论 {amount('comment_list')}（按成员汇总）"
                    if "未返回" in summary:errors.append("互动响应部分缺失")
            except RemoteError as e:
                if e.pause:raise
                summary="互动未取得"
                errors.append(str(e))
        body=str(obj("text").get("content") or "")
        title=str(obj("link").get("title") or "")
        if title and title not in body:body=(body+"\n"+title).strip()
        link=str(obj("link").get("url") or "")
        normalized={"moment_id":row["moment_id"],"creator":row.get("creator",""),
                    "create_time":created,"create_type":row.get("create_type"),"visible_type":row.get("visible_type"),
                    "text":body,"link":link,"location":obj("location"),"assets":files,
                    "interactions":stats,"summary":summary,"gaps":sorted(set(errors))}
        unit=Unit("企业微信 · "+row["moment_id"][:32],body,str(row.get("creator") or "企业发布"),
                  datetime.fromtimestamp(created,TZ).isoformat(timespec="seconds"),row["moment_id"],summary,link,
                  "、".join(sorted(set(errors))) or ("素材未请求" if media and not self.fetch_media else "仅限可见发表记录"),
                  "\n".join(entry["file"] for entry in files if entry.get("file")),"企微发表",self.identity)
        return normalized,unit,errors

