"""Day-boundary rules for collecting one target calendar day of Moments."""
from __future__ import annotations
import datetime as dt
import re

RX = re.compile(
    r"^(刚刚|刚才|今天|昨天|昨日|前天|"
    r"\d{1,3}(?:个?小时|分钟|秒|天)前|"
    r"(?:\d{4}年)?\d{1,2}月\d{1,2}日)"
)


def stamp(text: str) -> str:
    s = re.sub(r"\s", "", text or "")
    m = RX.match(s)
    return m[0] if m else ""


def classify(shown: str, captured_at: dt.datetime, target: dt.date) -> str:
    """Return keep | after | earlier | boundary | unknown.

    keep     -> on target day (retain)
    after    -> after target day (skip, do NOT stop scrolling)
    earlier  -> before target day (stop scrolling)
    boundary -> relative stamp straddles target midnight (retain with flag)
    unknown  -> unparsed (retain with flag, do not stop)
    """
    s = stamp(shown)
    capture_day = captured_at.date()
    if not s:
        return "unknown"

    if s in ("刚刚", "刚才", "今天"):
        if capture_day == target:
            return "keep"
        if capture_day > target:
            return "after"
        return "earlier"

    if s in ("昨天", "昨日"):
        day = capture_day - dt.timedelta(days=1)
        if day == target:
            return "keep"
        if day > target:
            return "after"
        return "earlier"

    if s == "前天":
        day = capture_day - dt.timedelta(days=2)
        if day == target:
            return "keep"
        if day > target:
            return "after"
        return "earlier"

    m = re.fullmatch(r"([1-9]\d*)天前", s)
    if m:
        day = capture_day - dt.timedelta(days=int(m[1]))
        if day == target:
            return "keep"
        if day > target:
            return "after"
        return "earlier"

    if "月" in s:
        nums = list(map(int, re.findall(r"\d+", s)))
        try:
            day = dt.date(nums[0] if len(nums) == 3 else captured_at.year, *nums[-2:])
        except (ValueError, IndexError):
            return "unknown"
        if day == target:
            return "keep"
        if day > target:
            return "after"
        return "earlier"

    m = re.match(r"(\d+)", s)
    if not m:
        return "unknown"
    n = int(m[1])
    if "小时" in s:
        unit = 3600
    elif "分钟" in s:
        unit = 60
    elif "秒" in s:
        unit = 1
    else:
        return "unknown"

    lo = captured_at - dt.timedelta(seconds=(n + 1) * unit)
    hi = captured_at - dt.timedelta(seconds=n * unit)
    if lo.date() == hi.date() == target:
        return "keep"
    if hi.date() < target:
        return "earlier"
    if lo.date() > target:
        return "after"
    # straddles a midnight around target
    if lo.date() <= target <= hi.date():
        # If the newer end is already past target, prefer skipping as after
        # when the older end is only barely on target (e.g. 5分钟前 at 00:05).
        if hi.date() > target and (target - lo.date()).days == 0 and (hi - lo) <= dt.timedelta(minutes=10):
            return "after"
        return "boundary"
    return "unknown"


def to_shilu_group(kind: str) -> str:
    """Map to Shilu groups. Only 'earlier' stops scrolling."""
    if kind == "keep":
        return "today"
    if kind == "earlier":
        return "earlier"
    if kind == "boundary":
        return "boundary"
    # after + unknown: do not stop
    return "unknown"


def is_ad(record: dict) -> tuple[bool, str]:
    person = record.get("person") or ""
    body = record.get("body") or ""
    extra = record.get("extra") or ""
    media = record.get("mediaText") or ""
    interaction = record.get("interaction") or ""
    blob = "\n".join([person, body, extra, media, interaction])
    strong = [
        (r"(^|[\s\|·•])广告([\s\|·•]|$)", "昵称或卡片旁出现「广告」"),
        (r"(^|[\s\|·•])推广([\s\|·•]|$)", "昵称或卡片旁出现「推广」"),
        (r"广告\s*$", "昵称末尾像广告标"),
    ]
    for pat, why in strong:
        if re.search(pat, person) or re.search(pat, extra):
            return True, why
    cta = ("了解更多", "立即购买", "立即查看", "查看详情", "去看看", "立即下载", "立即预约")
    if any(k in blob for k in cta) and re.search(r"广告|推广|赞助", blob):
        return True, "含广告/推广字样且有行动按钮文案"
    if re.search(r"(^|\n)\s*广告\s*($|\n)", extra) or re.search(r"(^|\n)\s*推广\s*($|\n)", extra):
        return True, "附加信息区有广告/推广标签"
    return False, ""


def estimate_published(shown: str, captured_at_iso: str) -> str:
    t = dt.datetime.fromisoformat(captured_at_iso)
    s = stamp(shown)
    if s in ("刚刚", "刚才"):
        return t.strftime("%Y-%m-%d %H:%M") + " 左右"
    m = re.fullmatch(r"(\d+)(分钟|小时|秒)前", s)
    if m:
        n, u = int(m[1]), m[2]
        sec = {"分钟": 60, "小时": 3600, "秒": 1}[u]
        lo = t - dt.timedelta(seconds=(n + 1) * sec)
        hi = t - dt.timedelta(seconds=n * sec)
        if lo.date() == hi.date():
            return "%s ~ %s" % (lo.strftime("%Y-%m-%d %H:%M"), hi.strftime("%H:%M"))
        return "%s ~ %s" % (lo.strftime("%Y-%m-%d %H:%M"), hi.strftime("%Y-%m-%d %H:%M"))
    if s in ("昨天", "昨日"):
        return "%s（仅知昨天，无具体钟点）" % (t.date() - dt.timedelta(days=1)).isoformat()
    if s == "前天":
        return "%s（仅知前天，无具体钟点）" % (t.date() - dt.timedelta(days=2)).isoformat()
    if "月" in s:
        return s
    return "无法估算"
