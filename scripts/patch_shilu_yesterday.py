"""Patch Shilu so one live run keeps a target day (usually yesterday).

Usage on Windows (Moments already open and unobstructed):

  python scripts/patch_shilu_yesterday.py --parent %LOCALAPPDATA%/Shilu/Library --target yesterday --pages 400 --refresh

Use --dry-patch to verify day mapping only (no WeChat UI).
Do not run a full capture while the user is busy unless they ask.
"""
from __future__ import annotations
import argparse
import datetime as dt
import sys
import ctypes
from pathlib import Path


def enable_dpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main(argv=None):
    enable_dpi()
    p = argparse.ArgumentParser(description="Shilu live capture retaining one target day")
    p.add_argument("--parent", type=Path, required=True)
    p.add_argument("--target", default="yesterday", help="yesterday | YYYY-MM-DD")
    p.add_argument("--pages", type=int, default=400)
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--stay", action="store_true")
    p.add_argument("--dry-patch", action="store_true")
    p.add_argument("--shilu-root", type=Path, default=Path(__file__).resolve().parents[1])
    args = p.parse_args(argv)

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    from day_rules import classify, to_shilu_group

    if args.target == "yesterday":
        target = dt.date.today() - dt.timedelta(days=1)
    else:
        target = dt.date.fromisoformat(args.target)

    print("target_day=", target.isoformat())
    print("pages=", args.pages, "refresh=", args.refresh)

    if args.dry_patch:
        at = dt.datetime.now()
        for s in ("刚刚", "1小时前", "16小时前", "昨天", "前天", "2天前", "12月15日"):
            kind = classify(s, at, target)
            print(s, "->", kind, "/", to_shilu_group(kind))
        print("dry-patch ok")
        return 0

    sys.path.insert(0, str(args.shilu_root))
    import shilu.vision as vision
    import shilu.timeline as timeline
    import shilu.evidence as evidence

    def bucket_keep_target(s, at, _target=target):
        return to_shilu_group(classify(s, at, _target))

    vision.bucket = bucket_keep_target

    _orig_put = timeline.Timeline.put

    def put_patched(self, shot, at, _target=target):
        from shilu import vision as v
        import shutil
        import asyncio
        from shilu.timeline import matching, close_to
        self.check()
        im = shot.normal
        if self.day is None:
            self.day = _target
            self.height = im.height
        if not hasattr(self, "_wall_day"):
            self._wall_day = at.date()
        elif at.date() != self._wall_day:
            self.reason = "采集时跨越午夜，本轮停在最后一屏。"
            return "end"
        if self.last is not None:
            match = v.align(self.last, im)
            if match is None:
                return "gap"
            shift, score = match
            if not shift:
                return "static"
            pos = self.frames[-1]["pos"] + shift
        else:
            shift = pos = score = 0
        if shutil.disk_usage(self.stage).free < 180 * 1024 ** 2:
            self.reason = "磁盘可用空间不足，已停止翻页。"
            return "end"
        for seq, fn in ((self.starts, v.avatars), (self.dividers, v.dividers)):
            for y in fn(im):
                if y < 3 or (fn == v.avatars and y + 50 >= im.height - 2):
                    continue
                if not matching(seq, pos + y):
                    seq.append(pos + y)
        for y in v.footer_y(im):
            self.check()
            mark = pos + y
            if any(-6 < mark - z < 46 for z in self.starts):
                continue
            near = close_to(self.markers, mark)
            if near is not None and self.markers[near]["votes"] >= 2:
                continue
            label, votes, group = asyncio.run(v.clock_read(im, y, at))
            k = near if near is not None else mark
            rec = dict(label=label, votes=votes, group=group, at=at.isoformat(timespec="seconds"), screen=len(self.frames) + 1)
            if near is None or votes > self.markers[near]["votes"]:
                self.markers[k] = rec
            if group == "earlier" and votes >= 2:
                self.boundary = k
                self.reason = "已翻至“%s”（早于目标日 %s），未保留该条及更早内容。" % (label, _target.isoformat())
                break
        self.starts.sort()
        self.dividers.sort()
        self.last = im
        idx = len(self.frames)
        native = self.stage / ("%05d.png" % idx)
        shot.raw.save(native, compress_level=2)
        self.frames.append(dict(at=at.isoformat(timespec="seconds"), pos=pos, shift=shift, score=round(score, 5),
                                file=native.name, raw=list(shot.raw.size)))
        self.emit("已接上第 %d 屏　·　识别到 %d 个时间栏　·　目标日 %s" % (idx + 1, len(self.markers), _target.isoformat()))
        if self.boundary is not None:
            return "end"
        if pos > self.height * 2 + max(self.markers or [0]) and len(self.frames) > 5:
            self.reason = "连续多屏未见新的时间栏。请查看原画面确认是否有缺口。"
            return "end"
        return "more"

    timeline.Timeline.put = put_patched

    _compile = evidence.compile_evidence

    async def compile_and_flag(track, out, topics, *, run_id):
        from day_rules import is_ad
        from shilu.files import save, read
        info, pages, records = await _compile(track, out, topics, run_id=run_id)
        all_recs = read(out / "逐条识别.json")
        for rec in all_recs:
            hit, why = is_ad(rec)
            rec["isAd"] = bool(hit)
            if hit:
                flags = list(rec.get("flags") or [])
                if not any(str(f).startswith("疑似广告") for f in flags):
                    flags.append("疑似广告:" + why)
                rec["flags"] = flags
        save(out / "逐条识别.json", all_recs)
        save(out / "广告过滤.json", [r for r in all_recs if r.get("isAd")])
        info = read(out / "采集信息.json")
        info["ads_flagged"] = sum(1 for r in all_recs if r.get("isAd"))
        info["target_day"] = target.isoformat()
        save(out / "采集信息.json", info)
        return info, pages, all_recs

    evidence.compile_evidence = compile_and_flag

    from shilu.pipeline import run
    root, info = run(
        args.parent.resolve(),
        source="现场",
        limit=args.pages,
        refresh=args.refresh,
        back=not args.stay,
    )
    print(info)
    return 0 if info.get("complete") else 2

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        print(type(e).__name__ + ":", e, file=sys.stderr)
        raise SystemExit(1)
