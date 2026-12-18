# 微信朋友圈按日归档

在 Windows 上主动打开电脑版微信的朋友圈，刷新、向下滚动、逐屏截图，再用本地文字识别整理成某一天的 Excel。广告会排除。不解密微信数据库，也不从进程内存读取密钥。

适合交给 Grok Bot：把本仓库拉到用户自己的 Windows 电脑上，按下面的步骤运行。采集结果留在那台电脑上，仓库里不含任何人的朋友圈内容。

## 能做什么

- 不需要使用者自己先打开朋友圈。脚本会把微信放到前面，点击左侧朋友圈，并回到顶部。
- 刷新后向下滚动并截屏，识别发布人、微信显示的时间、文字、图片里的文字、链接或附加信息、位置、点赞评论。
- 默认整理「前一天」。也可以指定某一天。
- 导出 Excel，并复制这次采集留下的逐条画面、媒体预览和原画面。
- 如果微信数据目录里已经有近期明文 mp4 缓存，会一并复制。没有播放过的视频不会凭空出现。

## 运行条件

- Windows 10 或 11，电脑版微信 4.x，并且已经登录。
- 电脑开机、没有锁屏、没有睡眠。锁屏时前台是锁屏界面，无法点击朋友圈。
- 微信窗口可见，不要被其他窗口挡住。
- Python 3.11，64 位。
- 只处理这台电脑上当前登录的微信。不要用来读取别人的账号。

## 安装

在仓库根目录执行：

```bat
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

识别模型已经放在 `shilu/models/`，不用另外下载。

## 一次采集

电脑保持解锁，微信已登录。然后在仓库根目录运行：

```bat
.venv\Scripts\python.exe scripts\run_capture_day.py --target yesterday
```

默认结果在 `%USERPROFILE%\moments-export\`：

- `朋友圈_YYYY-MM-DD.xlsx`
- `media\YYYY-MM-DD\screens\` 截屏
- `media\YYYY-MM-DD\videos\` 能找到的近期视频缓存

指定日期：

```bat
.venv\Scripts\python.exe scripts\run_capture_day.py --target 2026-12-15
```

改输出目录：

```bat
.venv\Scripts\python.exe scripts\run_capture_day.py --target yesterday --out D:\moments-export
```

只检查日期判断、不操作微信：

```bat
.venv\Scripts\python.exe scripts\patch_shilu_yesterday.py --dry-patch
.venv\Scripts\python.exe scripts\test_day_rules.py
```

## 分步运行

1. 打开朋友圈并回到顶部：

```bat
.venv\Scripts\python.exe scripts\open_moments.py
```

2. 采集目标日。`--parent` 是拾录资料库的父目录，默认就是 `%LOCALAPPDATA%\Shilu\Library`：

```bat
.venv\Scripts\python.exe scripts\patch_shilu_yesterday.py --parent "%LOCALAPPDATA%\Shilu\Library" --target yesterday --pages 500 --refresh
```

3. 导出 Excel：

```bat
.venv\Scripts\python.exe scripts\export_full_day.py --json "%LOCALAPPDATA%\Shilu\Library\拾录资料\可检索正文.json" --out "%USERPROFILE%\moments-export\朋友圈_前一天.xlsx" --day YYYY-MM-DD
```

把 `YYYY-MM-DD` 换成实际目标日。

## 代码分别做什么

| 文件 | 作用 |
| --- | --- |
| `scripts/open_moments.py` | 置前微信，点击左侧朋友圈，滚回顶部 |
| `scripts/patch_shilu_yesterday.py` | 调用拾录采集，停止条件改为保留目标日，翻到更早一天才停 |
| `shilu/desktop.py` | 真正执行刷新 `refresh()`、下滑 `turn()`、截屏 `read()` |
| `shilu/pipeline.py` | 把一次采集、识别和落盘串起来 |
| `scripts/export_full_day.py` | 从识别结果导出排除广告的 Excel |
| `scripts/day_rules.py` | 按朋友圈显示的相对时间判断属于哪一天，并判断疑似广告 |
| `scripts/run_capture_day.py` | 把打开、采集、导出和复制媒体串成一条命令 |
| `scripts/minimize_shilu.py` | 最小化拾录窗口，避免挡住微信 |

## 交给 Grok Bot 时怎么说

可以对 Grok Bot 说：

> 拉取这个仓库，在我这台已登录微信的 Windows 电脑上安装依赖，然后采集前一天的朋友圈，导出 Excel，并把文件发给我。电脑需要保持解锁。

Grok Bot 应按 [AGENTS.md](AGENTS.md) 执行。不要把采集到的朋友圈、截图或视频提交回这个公开仓库。

## 结果可能不全的地方

- 朋友圈显示的是「昨天」「N小时前」这类相对时间，不是精确发布时间。
- 折叠的「全文」默认不展开。
- 图片是列表里的截屏，默认不点开大图。
- 视频只有已经加载并留下明文缓存时才会被复制，而且不一定能对应到具体一条动态。
- 广告靠文字识别判断，可能漏判或误判。
- 锁屏、睡眠、窗口被遮挡时会失败。失败时不要用旧缓存冒充当天结果。

## 第三方模型

`shilu/models/` 里的 PP-OCRv5 模型来自 PaddleOCR，ONNX 版本由 RapidOCR 提供，按 Apache-2.0 分发，文件未改动。
