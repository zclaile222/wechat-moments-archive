# 给 Grok Bot 的执行说明

用户把这个仓库交给你，是为了在他自己的 Windows 电脑上归档微信朋友圈。按用户指定的日期做；没指定就做前一天。

## 开始前

1. 确认操作的是用户自己的 Windows 电脑，电脑版微信 4.x 已登录。
2. 确认电脑没有锁屏。如果前台是锁屏界面，停止，并告诉用户解锁后再采。不要用以前的缓存凑一份 Excel。
3. 不要解密 `sns.db`，不要提取微信密钥，不要点赞、评论或发布。
4. 不要把朋友圈正文、截图、视频或账号目录提交到 GitHub。

## 安装

在克隆下来的仓库根目录：

```bat
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

如果已经有 `.venv`，跳过重建。

## 采集

```bat
.venv\Scripts\python.exe scripts\run_capture_day.py --target yesterday
```

指定日期时把 `yesterday` 换成 `YYYY-MM-DD`。

这条命令会：

1. 运行 `scripts/open_moments.py`，置前微信并进入朋友圈顶部。
2. 运行 `scripts/patch_shilu_yesterday.py`，刷新、下滑、截屏，保留目标日。
3. 运行 `scripts/export_full_day.py`，导出排除广告的 Excel。
4. 把截屏复制到输出目录。若找到微信数据目录，再复制近期视频缓存。

## 交付

把生成的 `朋友圈_YYYY-MM-DD.xlsx` 发给用户，并说明截屏和视频所在目录。

同时说明这些限制：相对时间不是精确发布时间；折叠全文、大图和未播放视频可能不全；锁屏会导致失败。

如果命令失败，报告实际错误和当时的窗口状态，不要声称已经整理完成。
