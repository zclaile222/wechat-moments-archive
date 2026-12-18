"""Open WeChat Moments without user clicking. Read-only: foreground + click Moments + scroll top."""
from __future__ import annotations
import argparse, json, time, ctypes
from pathlib import Path
import win32gui, win32ui, win32con, win32api
from PIL import Image
import numpy as np

def enable_dpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

enable_dpi()
user32 = ctypes.WinDLL("user32", use_last_error=True)

def grab(x, y, w, h):
    hdc = win32gui.GetDC(0)
    src = win32ui.CreateDCFromHandle(hdc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, w, h)
    old = mem.SelectObject(bmp)
    try:
        mem.BitBlt((0, 0), (w, h), src, (x, y), win32con.SRCCOPY)
        return Image.frombytes("RGB", (w, h), bmp.GetBitmapBits(True), "raw", "BGRX")
    finally:
        mem.SelectObject(old)
        win32gui.DeleteObject(bmp.GetHandle())
        mem.DeleteDC()
        win32gui.ReleaseDC(0, hdc)

def find_weixin():
    wins = []
    def cb(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h) in ("微信", "Weixin", "WeChat"):
            wins.append(h)
        return True
    win32gui.EnumWindows(cb, None)
    if not wins:
        raise RuntimeError("未找到微信主窗口")
    def area(h):
        r = win32gui.GetWindowRect(h)
        return max(0, r[2] - r[0]) * max(0, r[3] - r[1])
    return sorted(wins, key=area, reverse=True)[0]

def minimize_title_substr(substrs):
    done = []
    def cb(h, _):
        if not win32gui.IsWindowVisible(h) or win32gui.IsIconic(h):
            return True
        t = win32gui.GetWindowText(h) or ""
        if any(s in t for s in substrs):
            win32gui.ShowWindow(h, 6)
            done.append(t[:40])
        return True
    win32gui.EnumWindows(cb, None)
    return done

def foreground_primary(h):
    if win32gui.IsIconic(h):
        win32gui.ShowWindow(h, 9)
        time.sleep(0.2)
    win32gui.ShowWindow(h, 1)
    win32gui.SetWindowPos(h, -2, 40, 40, 1280, 800, 0x0040)
    time.sleep(0.2)
    win32gui.ShowWindow(h, 3)
    time.sleep(0.35)
    fg = user32.GetForegroundWindow()
    cur = ctypes.windll.kernel32.GetCurrentThreadId()
    fgt = user32.GetWindowThreadProcessId(fg, None)
    attached = False
    if fgt and fgt != cur:
        attached = bool(user32.AttachThreadInput(cur, fgt, True))
    try:
        win32gui.BringWindowToTop(h)
        win32gui.SetForegroundWindow(h)
    finally:
        if attached:
            user32.AttachThreadInput(cur, fgt, False)
    time.sleep(0.35)
    return user32.GetForegroundWindow() == h

def click(x, y):
    prev = win32api.GetCursorPos()
    win32api.SetCursorPos((int(x), int(y)))
    time.sleep(0.08)
    win32api.mouse_event(2, 0, 0, 0, 0)
    win32api.mouse_event(4, 0, 0, 0, 0)
    time.sleep(0.05)
    win32api.SetCursorPos(prev)

def green(tile):
    a = np.asarray(tile)
    r, g, b = a[:, :, 0].astype(int), a[:, :, 1].astype(int), a[:, :, 2].astype(int)
    return int(((g > 110) & (r < 50) & (b < 140) & (g > b)).sum())

def moments_selected(ox, oy, scale=1.0):
    def px(n):
        return int(round(n * scale))
    # At DPI-aware 1920-wide WeChat, Moments rail icon ~ y=288
    best = 0
    for y in (288, 300, 268, 320):
        tile = grab(ox + px(15), oy + px(y), px(45), px(45))
        g = green(tile)
        if g > best:
            best = g
    return best, 285 <= best <= 900

def open_moments(out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    minimized = minimize_title_substr(["拾录", "朋友圈工作台", "Shilu"])
    h = find_weixin()
    fg = foreground_primary(h)
    ox, oy = win32gui.ClientToScreen(h, (0, 0))
    cw, ch = win32gui.GetClientRect(h)[2:]
    scale = user32.GetDpiForWindow(h) / 120.0
    report = {
        "fg": fg,
        "minimized": minimized,
        "client": [cw, ch],
        "origin": [ox, oy],
        "scale": scale,
        "dpi_aware": True,
    }
    g0, ok0 = moments_selected(ox, oy, scale)
    report["green_before"] = g0
    report["selected_before"] = ok0
    icon_x = ox + int(round(32 * scale))
    if not ok0:
        for y in (288, 268, 300, 248, 320, 228, 350, 200):
            click(icon_x, oy + int(round(y * scale)))
            time.sleep(0.9)
            g, ok = moments_selected(ox, oy, scale)
            report.setdefault("tries", []).append({"y": y, "green": g, "ok": ok})
            if ok:
                report["icon_y"] = y
                break
    g1, ok1 = moments_selected(ox, oy, scale)
    report["green_after"] = g1
    report["selected_after"] = ok1
    if ok1:
        # Re-click Moments to jump to cover (WeChat 4.x), then scroll up
        y_icon = report.get("icon_y", 288)
        click(icon_x, oy + int(round(y_icon * scale)))
        time.sleep(1.2)
        fx, fy = ox + min(700, cw // 2), oy + ch // 2
        prev = win32api.GetCursorPos()
        for _ in range(18):
            win32api.SetCursorPos((fx, fy))
            time.sleep(0.03)
            win32api.mouse_event(0x0800, 0, 0, 600, 0)
            win32api.SetCursorPos(prev)
            time.sleep(0.12)
        report["scrolled_top"] = True
    grab(ox, oy, min(cw, 1400), min(ch, 900)).resize((700, 450)).save(out_dir / "preview.png")
    (out_dir / "open_moments.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("selected_after") else 2

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path.home() / "moments-export" / "open-moments")
    args = ap.parse_args()
    try:
        raise SystemExit(open_moments(args.out))
    except Exception as e:
        print(type(e).__name__ + ":", e)
        raise SystemExit(1)

if __name__ == "__main__":
    main()
