"""Synthetic records for the offline field demonstration."""
from datetime import datetime
import csv
import json
import os
from pathlib import Path
import shutil

SAMPLES=[
    ("M-101","林岚", "09:10","需要采购 300 套节日礼盒，下周三前能打样的厂家请发报价。","1 条评论"),
    ("M-102","岸边书店","09:18","周六下午的手工装帧工作坊开放报名，限 12 人。","3 个赞"),
    ("M-103","山谷咖啡","09:32","新店本周日试营业，首批埃塞豆今天到货。","8 个赞"),
    ("M-104","南城工作室","10:05","正在寻找合作伙伴，一起为本地品牌提供产品摄影与包装设计。","2 条评论"),
    ("M-105","陈一","10:21","有没有做环保包装的工厂？要订两千份纸袋，最好这周能给到样品。","待回复"),
    ("M-106","夏木","10:48","门店招聘一位咖啡师，有烘焙经验优先。","1 条评论"),
    ("M-107","东岸设计","11:05","需要采购一批展架，请有现货的朋友回复。","2 条评论"),
    ("M-108","周青","11:30","周末和家人去湖边散步，赶上了日落。","6 个赞"),
]

def seed(folder):
    folder.mkdir(parents=True,exist_ok=True)
    day=datetime.now().strftime("%Y-%m-%d")
    path=folder/"01-虚构资料.csv"
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(["动态ID","发布人","发布时间","正文","互动"])
        for key,person,shown,body,comments in SAMPLES:
            w.writerow([key,person,day+" "+shown,body,comments])
    media=Path(__file__).resolve().parent.parent/"demo"
    for name in ("02-虚构截图.png","03-虚构录屏.mp4"):
        shutil.copyfile(media/name,folder/name)
    shutil.copyfile(path,folder/"04-同内容副本.csv")

def update(folder):
    day=datetime.now().strftime("%Y-%m-%d")
    second=[dict(zip(["动态ID","发布人","发布时间","正文","互动"],[i,n,day+" "+t,b,c])) for i,n,t,b,c in (
        ("M-102","岸边书店","09:18","周六的手工装帧工作坊改到周日下午三点，报名仍有效。","3 个赞 · 2 条评论"),
        ("M-107","东岸设计","11:05","展架采购已解决，感谢大家，无需推荐。","4 条评论"),
        ("M-109","深蓝印务","12:10","正在寻找长期合作的纸品渠道伙伴，希望先做小批量试单。","1 个赞"),
        ("M-103","山谷咖啡","09:32","新店本周日试营业，首批埃塞豆今天到货。","8 个赞"),
    )]
    (folder/"05-互动与内容更新.json").write_text(json.dumps(second,ensure_ascii=False,indent=2),encoding="utf8")

