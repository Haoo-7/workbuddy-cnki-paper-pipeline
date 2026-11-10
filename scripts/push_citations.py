"""把知网被引数写进 Zotero 条目的 extra，供 Jasminum 的「知网引用数」列显示。

用法：
    python push_citations.py --items merged.json --keys zotero_keys.json \
        [--snapshot 2026-11-10]

前提：merged.json 每条带 cited 字段（检索阶段从结果列表被引列抓的）。
没有这个字段说明抓取时漏了被引列，先回去补抓，别在这里编数字。

extra 写成两行，第一行是 Jasminum 的解析格式（必须原样，不能改成中文键名）：
    CNKICite: 30
    CNKI 被引: 30；快照 2026-11-10

Jasminum 按 line.split(": ") 取键名并精确匹配 "CNKICite"（键名区分大小写、
冒号后必须有空格）。Zotero 的「引用」列是 zoterocitation 插件的 Word 引文
文本，跟被引数无关，别指望写这一列。

write_metadata 的 fields 是 patch 语义——只传 extra 不动其他字段，但 extra
字段本身是整段替换。条目里可能已有别的插件写的 extra，所以先读旧值合并，
只替换/追加 CNKICite 行，避免洗掉别人的数据。

输出 citations_report.json：[[num, key, cited, ok], ...]
"""

import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zotero_mcp as Z

CITE_KEY = "CNKICite"


def merge_extra(old_extra, cited, snapshot):
    """保留旧 extra 的其他行，替换/追加 CNKICite 行与说明行。"""
    keep = []
    for line in (old_extra or "").splitlines():
        name = line.split(": ", 1)[0]
        if name not in (CITE_KEY, "CNKI 被引"):
            keep.append(line)
    keep.append("%s: %d" % (CITE_KEY, cited))
    keep.append("CNKI 被引: %d；快照 %s" % (cited, snapshot))
    return "\n".join(keep)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--items", required=True, help="merged.json，每条含 cited 字段")
    ap.add_argument("--keys", required=True, help="push_zotero.py 输出的 zotero_keys.json")
    ap.add_argument("--snapshot", default=datetime.date.today().isoformat())
    ap.add_argument("--mcp", default=Z.MCP_URL)
    ap.add_argument("--out", default="citations_report.json")
    a = ap.parse_args()

    if not Z.mcp_alive(a.mcp):
        sys.exit("Zotero MCP 不可用（23120/mcp）。确认 Zotero 已开且装了 zotero-integrated-mcp。")

    items = {int(it.get("num", 0)): it for it in json.load(open(a.items, encoding="utf-8"))}
    prev = json.load(open(a.keys, encoding="utf-8"))

    report = []
    for num_s, key, status in prev.get("report", []):
        num = int(num_s)
        it = items.get(num)
        if not key or not it or not str(status).startswith(("pdf", "attach")):
            # skip-dup / skip-exists / create-fail 的条目没有 key 或没入库，跳过
            continue
        if "cited" not in it:
            sys.exit("merged.json 缺 cited 字段（num=%s）。先在检索阶段补抓被引列。" % num)
        cited = int(it.get("cited") or 0)

        # 读旧 extra（get_item_details 返回顶层字段，无 data 包装，做兼容取值）
        det = Z.call("get_item_details", {"itemKey": key}, a.mcp)
        data = det.get("data", det) if isinstance(det, dict) else {}
        old_extra = data.get("extra", "")

        new_extra = merge_extra(old_extra, cited, a.snapshot)
        Z.call("write_metadata", {"itemKey": key, "fields": {"extra": new_extra}}, a.mcp)
        report.append([num, key, cited, True])
        print("%-4s cited=%-3s -> %s" % (num, cited, key), flush=True)

    json.dump(report, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    total = sum(r[2] for r in report)
    print("写入 %d 条，被引合计 %d；报告写入 %s" % (len(report), total, a.out))
    print("验证：用 REST GET /api/users/0/items/%s 看回写值，或在 Zotero 里装 Jasminum 开「知网引用数」列。" % report[0][1] if report else "")


if __name__ == "__main__":
    main()
