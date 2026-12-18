from datetime import datetime, date
from day_rules import classify, is_ad, to_shilu_group

at = datetime(2026, 12, 17, 0, 5, 0)
target = date(2026, 12, 16)
cases = [
    ("刚刚", "after"),
    ("5分钟前", "after"),
    ("1小时前", "keep"),
    ("16小时前", "keep"),
    ("18小时前", "keep"),
    ("昨天", "keep"),
    ("前天", "earlier"),
    ("2天前", "earlier"),
    ("12月15日", "earlier"),
    ("12月16日", "keep"),
    ("24小时前", "boundary"),
]
failed = 0
for shown, expect in cases:
    got = classify(shown, at, target)
    ok = got == expect
    failed += not ok
    print(("OK" if ok else "FAIL"), shown, "->", got, "expected", expect, "shilu", to_shilu_group(got))

at2 = datetime(2026, 12, 16, 23, 50, 0)
for shown, expect in [("刚刚", "keep"), ("1小时前", "keep"), ("昨天", "earlier"), ("23小时前", "boundary")]:
    got = classify(shown, at2, date(2026, 12, 16))
    ok = got == expect
    failed += not ok
    print(("OK" if ok else "FAIL"), "eve", shown, "->", got, "expected", expect)

ads = [
    ({"person": "某品牌 广告", "body": "新品上市", "extra": "", "mediaText": "", "interaction": ""}, True),
    ({"person": "好友小王", "body": "今天去看了广告牌", "extra": "", "mediaText": "", "interaction": ""}, False),
    ({"person": "某店", "body": "限时优惠", "extra": "了解更多", "mediaText": "推广", "interaction": ""}, True),
    ({"person": "好友", "body": "分享一篇文章", "extra": "上海", "mediaText": "", "interaction": "张三"}, False),
]
for rec, expect in ads:
    got, why = is_ad(rec)
    ok = got == expect
    failed += not ok
    print(("OK" if ok else "FAIL"), "ad", rec["person"], got, why or "-", "expected", expect)

print("FAILED", failed)
raise SystemExit(failed)
