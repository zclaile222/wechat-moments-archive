"""Minimize 拾录 / 朋友圈工作台 windows so they do not occlude WeChat."""
import win32gui

def main():
    done = []
    def cb(h, _):
        if not win32gui.IsWindowVisible(h) or win32gui.IsIconic(h):
            return True
        t = win32gui.GetWindowText(h) or ""
        if "拾录" in t or "朋友圈工作台" in t:
            win32gui.ShowWindow(h, 6)
            done.append(t[:40])
        return True
    win32gui.EnumWindows(cb, None)
    print("minimized", done)

if __name__ == "__main__":
    main()
