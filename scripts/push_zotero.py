"""把 merged.json 推进 Zotero：建条目 → 挂 PDF → 归入分类。

用法：
    python push_zotero.py --items merged.json --collection QNNTBIM4 \
        [--tags 蓝鼎元,潮汕] [--skip 3,15] [--pre-keyed pk.json] \
        [--item-type journalArticle] [--attach-only zotero_keys.json]

字段按 item-type 分流（Zotero 对无效字段直接报错，硬塞必失败）：
    journalArticle → publicationTitle（期刊名）
    thesis         → university（学位授予单位，取 merged.json 的 source 列）
    book           → publisher
thesis / book 不写 volume / issue / pages（期刊字段塞进这两类同样报错）。

参数：
    --skip        逗号分隔的 num 列表，跳过（通常是 dedup_check 报出的重复项）
    --pre-keyed   JSON {"num": "已有条目key"}，对这些 num 改为更新元数据而非新建
                  （用于复用误建的条目，避免库里多一条孤儿）
    --attach-only 上一次输出的 zotero_keys.json。只给 report 里 status != pdf-ok
                  且已有 key 的条目补挂 PDF，不新建条目——下载是后补时的恢复路径。
                  items 仍要传（取 file 路径与标题）。

输出 zotero_keys.json：{"keys":[...], "report":[...]}，供后续加分类/校验/补挂用。
report 行结构 [num, key, status]；status ∈ skip-dup / skip-exists / create-fail /
pdf-ok / pdf-missing。脚本自报状态不可信，最终以磁盘 %PDF- 对账为准。
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zotero_mcp as Z

# 各 item-type 允许的题录字段（source 列的映射名不同）
SOURCE_FIELD = {
    "journalArticle": "publicationTitle",
    "thesis": "university",
    "book": "publisher",
}


def build_fields(it, item_type):
    src_key = SOURCE_FIELD.get(item_type, "publicationTitle")
    f = {
        "title": it["title"],
        src_key: it.get("source", ""),
        "date": str(it.get("year", "")),
        "language": "zh-CN",
    }
    if it.get("href"):
        f["url"] = it["href"]
    if it.get("abstract"):
        f["abstractNote"] = it["abstract"]
    # 卷/期/页码只对期刊有意义；学位论文与图书塞了会报 is not a valid field
    if item_type == "journalArticle":
        for src, dst in (("volume", "volume"), ("issue", "issue"), ("pages", "pages")):
            v = it.get(src)
            if v:
                f[dst] = str(v)
    return f


def norm(title):
    t = (title or "").lower()
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]", "", t)


def attach_pdf(it, key, mcp):
    pdf = it.get("file", "")
    if pdf and os.path.exists(pdf):
        r = Z.call("write_item", {"action": "import", "filePath": Z.win_path(pdf),
                                  "parentItemKey": key,
                                  "title": it["title"] + "（PDF）"}, mcp)
        return bool(r.get("success")) if isinstance(r, dict) else False
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--items", required=True)
    ap.add_argument("--collection", required=True)
    ap.add_argument("--tags", default="")
    ap.add_argument("--skip", default="")
    ap.add_argument("--pre-keyed", default="")
    ap.add_argument("--item-type", default="journalArticle",
                    choices=sorted(SOURCE_FIELD),
                    help="条目类型，决定 source 列映射到哪个字段")
    ap.add_argument("--attach-only", default="", metavar="KEYS_JSON",
                    help="上一轮输出的 zotero_keys.json：只补挂 PDF，不新建条目")
    ap.add_argument("--mcp", default=Z.MCP_URL)
    ap.add_argument("--rest", default=Z.REST_BASE)
    ap.add_argument("--force", action="store_true",
                    help="关掉重跑保护：即使分类里已有同名条目也新建（会产生副本）")
    ap.add_argument("--out", default="zotero_keys.json")
    a = ap.parse_args()

    if not Z.mcp_alive(a.mcp):
        sys.exit("Zotero MCP 不可用（23120/mcp）。确认 Zotero 已开且装了 zotero-integrated-mcp。")

    items = json.load(open(a.items, encoding="utf-8"))
    by_num = {int(it.get("num", 0)): it for it in items}
    tags = [t.strip() for t in a.tags.split(",") if t.strip()]

    keys, report = [], []

    # ── 补挂模式：不新建条目，只给缺 PDF 的既有条目补附件 ──
    if a.attach_only:
        prev = json.load(open(a.attach_only, encoding="utf-8"))
        for num_s, key, status in prev.get("report", []):
            num = int(num_s)
            it = by_num.get(num)
            if not key or not it:
                continue
            ok = attach_pdf(it, key, a.mcp)
            report.append([num, key, "pdf-ok" if ok else "pdf-missing"])
            keys.append(key)
            print("%-4s attach:%s (%s)" % (num, "ok" if ok else "仍缺", key), flush=True)
        if keys:
            Z.call("add_items_to_collection",
                   {"collectionKey": a.collection, "itemKeys": keys}, a.mcp)
        json.dump({"keys": keys, "report": report}, open(a.out, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        print("补挂完成：尝试 %d 条，输出 %s" % (len(report), a.out))
        return

    # ── 正常模式 ──
    skip = {int(x) for x in a.skip.split(",") if x.strip()}
    pre = {int(k): v for k, v in json.load(open(a.pre_keyed, encoding="utf-8")).items()} if a.pre_keyed else {}

    # 重跑保护：分类里已有同名条目就跳过，避免重复执行灌进第二批副本
    existing = set()
    if not a.force:
        try:
            existing = {norm(x["data"].get("title", "")) for x in Z.collection_items(a.collection, base=a.rest)}
        except Exception as exc:  # noqa: BLE001
            print("警告：读不到目标分类（%s），重跑保护失效，请确认 key 正确。" % repr(exc)[:80])

    for it in items:
        num = int(it.get("num", 0))
        if num in skip:
            report.append([num, "", "skip-dup"])
            print("%-4s SKIP (重复)" % num, flush=True)
            continue
        if norm(it.get("title", "")) in existing:
            report.append([num, "", "skip-exists"])
            print("%-4s SKIP (分类里已有同名条目)" % num, flush=True)
            continue

        fields = build_fields(it, a.item_type)
        creators = [{"creatorType": "author", "lastName": x} for x in it.get("authors", []) if x.strip()]
        it_tags = list(tags)
        for kw in (it.get("keywords") or "").split(";"):
            kw = kw.strip()
            if kw and kw not in it_tags:
                it_tags.append(kw)
        it_tags = it_tags[:8]

        key = pre.get(num)
        if key:
            Z.call("write_metadata", {"itemKey": key, "fields": fields, "creators": creators}, a.mcp)
            if it_tags:
                Z.call("write_tag", {"action": "add", "itemKey": key, "tags": it_tags}, a.mcp)
        else:
            res = Z.call("write_item", {"action": "create", "itemType": a.item_type,
                                        "fields": fields, "creators": creators, "tags": it_tags}, a.mcp)
            key = (res.get("data") or {}).get("itemKey") if isinstance(res, dict) else None
            if not key:
                report.append([num, "", "create-fail: " + str(res)[:100]])
                print("%-4s CREATE FAIL %s" % (num, str(res)[:160]), flush=True)
                continue

        ok = attach_pdf(it, key, a.mcp)
        keys.append(key)
        report.append([num, key, "pdf-ok" if ok else "pdf-missing"])
        print("%-4s %s pdf:%s" % (num, key, "ok" if ok else "缺失/失败"), flush=True)

    if keys:
        r = Z.call("add_items_to_collection", {"collectionKey": a.collection, "itemKeys": keys}, a.mcp)
        print("\n加入分类：%s" % json.dumps(r, ensure_ascii=False)[:200])

    json.dump({"keys": keys, "report": report}, open(a.out, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("共处理 %d 条，key 清单写入 %s" % (len(keys), a.out))


if __name__ == "__main__":
    main()
