"""Build a full-day Excel from Shilu 可检索正文.json / 逐条识别.json, excluding ads."""
from __future__ import annotations
import argparse
import json
import shutil
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from day_rules import is_ad, estimate_published, classify
import datetime as dt

COLS = [
    "序号", "发布人", "微信显示时间", "估算发布时间", "文字内容", "图片内文字",
    "链接或附加信息", "位置", "媒体数量", "是否有视频", "点赞或评论", "是否疑似广告", "备注",
]

def split_extra(extra: str):
    extra = (extra or "").strip()
    if not extra:
        return "", ""
    # Location often looks like 城市·地点 or bare city names already seen in samples.
    if "·" in extra or extra.endswith("店") or extra in {"上海", "武汉", "北京", "广州", "深圳"}:
        return "", extra
    if ("http://" in extra) or ("https://" in extra) or ("www." in extra.lower()):
        return extra, ""
    return extra, ""


def build(records, day, out_xlsx, source_note):
    wb = Workbook()
    ws = wb.active
    ws.title = "朋友圈明细"
    ws.append(COLS)
    hdr = PatternFill("solid", fgColor="1F4E5F")
    thin = Side(style="thin", color="D0D7DE")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = hdr
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = border

    kept = ads = 0
    n = 0
    for r in records:
        hit, why = is_ad(r)
        if r.get("isAd") or hit:
            ads += 1
            continue
        if day:
            try:
                kind = classify(r.get("shown") or "", dt.datetime.fromisoformat(r["at"]), dt.date.fromisoformat(day))
            except Exception:
                kind = "unknown"
            if kind == "after":
                continue
        n += 1
        kept += 1
        link, loc = split_extra(r.get("extra") or "")
        # If extra was classified as location empty and link empty, put raw extra into 链接或附加信息
        if not link and not loc and r.get("extra"):
            link = r.get("extra")
        vh = r.get("videoHint") or ""
        video = "是（有播放图标）" if vh == "播放图标" else ("疑似（画面有变化）" if vh else "否")
        media_n = len(r.get("previews") or [])
        notes = []
        for f in r.get("flags") or []:
            if str(f).startswith("疑似广告"):
                continue
            notes.append({
                "无可见配文": "无文字配文，仅图片/视频",
                "表情见配文原图": "配文含表情，文字里可能丢失",
                "昵称含图形": "昵称含图形或表情，OCR 可能不全",
                "有折叠文字": "正文有「全文」折叠，只识别到可见部分",
                "仅表情或图形": "内容只有表情或图形",
            }.get(f, f))
        inter = r.get("interaction") or ""
        if inter and "：" not in inter and "回复" not in inter:
            notes.append("互动区只有人名，多为点赞")
        elif inter:
            notes.append("互动区含评论")
        mt = r.get("mediaText") or ""
        if mt == "-1":
            mt = ""
            notes.append("图片内文字识别异常，已忽略")
        body = r.get("body") or "（无文字）"
        est = estimate_published(r.get("shown") or "", r.get("at") or "")
        ws.append([
            n, r.get("person") or "", r.get("shown") or "", est, body, mt,
            link, loc, media_n, video, inter, "否", "；".join(notes),
        ])

    widths = [6, 22, 12, 24, 44, 32, 24, 18, 9, 16, 36, 10, 36]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
            c.border = border
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = "A1:M%d" % ws.max_row

    info = wb.create_sheet("说明")
    info.append(["项目", "说明"])
    for row in [
        ("目标日期", day),
        ("保留条数", kept),
        ("疑似广告已排除", ads),
        ("来源", source_note),
        ("全量包含", "文字配文、图片内文字、列表内可见缩略图数量、视频线索、位置/链接附加信息、可见点赞与评论、逐条画面截图路径（在拾录资料库内）"),
        ("可能不全", "折叠「全文」未展开的文字；未点开的大图清晰度；未播放则可能没有本地 mp4；被遮挡的互动；广告误判/漏判"),
        ("广告规则", "OCR 命中「广告/推广」标签，或「广告/推广/赞助」+行动按钮文案（了解更多等）"),
    ]:
        info.append(list(row))
    info.column_dimensions["A"].width = 18
    info.column_dimensions["B"].width = 100
    for c in info[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = hdr
    wb.save(out_xlsx)
    return kept, ads


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--day", default="")
    args = ap.parse_args()
    data = json.loads(args.out.with_suffix(".json").read_text(encoding="utf-8") if False else args.json.read_text(encoding="utf-8"))
    records = data["records"] if isinstance(data, dict) else data
    day = args.day or (data.get("day") if isinstance(data, dict) else "")
    kept, ads = build(records, day, args.out, str(args.json))
    print("wrote", args.out, "kept", kept, "ads_excluded", ads)

if __name__ == "__main__":
    main()
