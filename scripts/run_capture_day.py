"""Open WeChat Moments, capture one day, and export an Excel without ads.

Default target is yesterday. Paths are relative to this repository, so another
Windows user can run it after cloning. Does not decrypt WeChat databases.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import shutil
import subprocess
import sys
import time
import ctypes
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent


def enable_dpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def resolve_day(value: str) -> dt.date:
    if value == "yesterday":
        return dt.date.today() - dt.timedelta(days=1)
    if value == "today":
        return dt.date.today()
    return dt.date.fromisoformat(value)


def find_wechat_files(explicit: Path | None) -> Path | None:
    candidates = []
    if explicit:
        candidates.append(explicit)
    env = os.environ.get("WECHAT_FILES")
    if env:
        candidates.append(Path(env))
    home = Path.home()
    candidates.extend([
        home / "Documents" / "xwechat_files",
        home / "xwechat_files",
        Path("D:/软件/xwechat_files"),
    ])
    for item in candidates:
        if item and item.exists():
            return item
    return None


def copy_recent_videos(cache: Path, dest: Path, hours: int = 36) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    for video in cache.glob("**/cache/*/Sns/Video/**/*.mp4"):
        if time.time() - video.stat().st_mtime <= hours * 3600:
            shutil.copy2(video, dest / video.name)
            n += 1
    return n


def main(argv=None) -> int:
    enable_dpi()
    ap = argparse.ArgumentParser(description="Capture one day of WeChat Moments into Excel")
    ap.add_argument("--target", default="yesterday", help="yesterday | today | YYYY-MM-DD")
    ap.add_argument("--pages", type=int, default=500)
    ap.add_argument("--out", type=Path, default=Path.home() / "moments-export")
    ap.add_argument("--parent", type=Path, default=Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Shilu" / "Library")
    ap.add_argument("--wechat-files", type=Path, default=None, help="Optional WeChat data folder, used only to copy already-cached mp4 files")
    ap.add_argument("--skip-open", action="store_true", help="Do not click into Moments; use when it is already open at the top")
    args = ap.parse_args(argv)

    day = resolve_day(args.target)
    out = args.out.expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    py = sys.executable

    if not args.skip_open:
        print("step1 open moments")
        opened = subprocess.run([py, str(SCRIPTS / "open_moments.py"), "--out", str(out / "open-moments-run")])
        if opened.returncode != 0:
            print("open_moments failed")
            return opened.returncode
        subprocess.run([py, str(SCRIPTS / "minimize_shilu.py")], check=False)

    print("step2 capture", day.isoformat())
    cmd = [
        py, str(SCRIPTS / "patch_shilu_yesterday.py"),
        "--parent", str(args.parent),
        "--target", day.isoformat(),
        "--pages", str(args.pages),
        "--refresh",
        "--shilu-root", str(REPO),
    ]
    captured = subprocess.run(cmd, cwd=str(REPO))
    print("capture exit", captured.returncode)

    lib = args.parent / "拾录资料"
    src_json = lib / "可检索正文.json"
    if not src_json.exists():
        print("no json:", src_json)
        return captured.returncode or 2

    xlsx = out / ("朋友圈_" + day.isoformat() + ".xlsx")
    subprocess.run([
        py, str(SCRIPTS / "export_full_day.py"),
        "--json", str(src_json),
        "--out", str(xlsx),
        "--day", day.isoformat(),
    ], check=False)

    batch_root = lib / "批次"
    if batch_root.exists():
        batches = [p for p in batch_root.iterdir() if p.is_dir()]
        if batches:
            latest = max(batches, key=lambda p: p.stat().st_mtime)
            dest = out / "media" / day.isoformat() / "screens"
            dest.mkdir(parents=True, exist_ok=True)
            for sub in ("逐条画面", "媒体预览", "原画面"):
                source = latest / sub
                if source.exists():
                    target = dest / sub
                    if target.exists():
                        shutil.rmtree(target)
                    shutil.copytree(source, target)
            print("copied screens from", latest)

    cache = find_wechat_files(args.wechat_files)
    if cache:
        n = copy_recent_videos(cache, out / "media" / day.isoformat() / "videos")
        print("copied videos", n, "from", cache)
    else:
        print("copied videos 0 (WeChat data folder not found; screenshots are still saved)")

    print("excel", xlsx, xlsx.exists())
    return 0 if xlsx.exists() else (captured.returncode or 2)


if __name__ == "__main__":
    raise SystemExit(main())
