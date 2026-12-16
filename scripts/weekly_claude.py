#!/usr/bin/env python3
"""
Weekly edition without an Anthropic API key. A scheduled Claude session does the searching (through the
Telem connector) and the writing; this script does the sorting, matching, checking and saving.
Claude follows scripts/WEEKLY.md, which runs these steps in order:

  hn      read the Hacker News results, write .work/stories.json and print the planning instructions
  posts   match the Telem results to stories, write .work/digest_prompt.txt
  draft   combine with .work/digest.json, write .work/to_translate.json
  finish  add .work/translations.json, check everything and write site/data

Telem results are read from this session's own transcript, and from any text files in .work/telem/.
Nothing in site/data changes unless every check in "finish" passes.
"""
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import daily as d

WORK = d.ROOT / ".work"
TOP_N, LAUNCH_N = 25, 5


def load(name):
    p = WORK / name
    if not p.exists():
        sys.exit(f"Missing {p}. Do the earlier steps first.")
    return json.loads(p.read_text())


def save(name, obj):
    WORK.mkdir(exist_ok=True)
    (WORK / name).write_text(obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, indent=1))


def telem_texts():
    """Every Telem result text from this session."""
    out = []

    def add(t):
        try:
            t = json.loads(t)["result"]
        except Exception:
            pass
        if isinstance(t, str) and ("### Query 1" in t or "### https://hn.algolia.com" in t):
            out.append(t)

    def walk(o):
        if isinstance(o, str):
            add(o)
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    home = Path.home() / ".claude" / "projects"
    newest = max(home.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, default=None)
    if newest:
        for line in newest.open(errors="ignore"):
            if "### " in line and '"tool_result"' in line:
                try:
                    walk(json.loads(line))
                except ValueError:
                    pass
        for f in newest.with_suffix("").glob("**/*.txt"):
            add(f.read_text(errors="ignore"))
    for f in (WORK / "telem").glob("*"):
        add(f.read_text(errors="ignore"))
    return out


def hn():
    since = time.time() - (d.DAYS + 0.5) * 86400
    hits, kinds = {}, {}
    for t in telem_texts():
        for url, body in re.findall(r"### (https://hn\.algolia\.com\S+)\nStatus: succeeded\s+(\{.*?\})\s*(?=\n### |\Z)", t, re.S):
            m = re.search(r"created_at_i(?:%3E|>)(\d+)", url)
            if not m or int(m[1]) < since:
                continue
            try:
                data = json.loads(re.sub(r'\\(?![\\"/bfnrtu])', "", body))
            except ValueError:
                print("Could not read one Hacker News result. Fetch it again with a smaller hitsPerPage.")
                continue
            for h in data["hits"]:
                hits[h["objectID"]] = h
                if "show_hn" in url or "launch_hn" in url:
                    kinds[h["objectID"]] = "launch"
    if not hits:
        sys.exit("No Hacker News results found. Fetch the two addresses in scripts/WEEKLY.md first.")
    ranked = sorted(hits.values(), key=lambda h: -(h.get("points") or 0))
    top = [h for h in ranked if (h.get("points") or 0) > 100][:TOP_N]
    ids = {h["objectID"] for h in top}
    extra = [h for h in ranked if h["objectID"] in kinds and h["objectID"] not in ids and d.AI_RX.search(h["title"])][:LAUNCH_N]
    rows = []
    for h in top + extra:
        link = "https://news.ycombinator.com/item?id=" + h["objectID"]
        rows.append({"id": h["objectID"], "kind": "ai_launch" if h in extra else "top", "title": h["title"], "url": h.get("url") or link,
                     "hn_url": link, "points": h.get("points") or 0, "comments": h.get("num_comments") or 0})
    save("stories.json", rows)
    print(d.PLAN_PROMPT.format(stories="\n".join(f'{s["id"]} | {s["title"]} | {s["url"]}' for s in rows)))
    print("Save that JSON as .work/plan.json")


def post_key(u):
    q = parse_qs(urlparse(u).query)
    if "weixin" in u and "mid" in q:
        return "wx" + q["mid"][0] + "/" + q.get("idx", ["1"])[0]
    return re.sub(r"^https?://(www\.)?", "", u.split("#")[0].split("?")[0]).rstrip("/")


def posts():
    found = {}
    for t in telem_texts():
        for block in re.split(r"\n### Query \d+: ", t)[1:]:
            for m in re.finditer(r"\[[\w ,+]+\] URL: (\S+)\nTitle: (.*?)\n(?:Published: \S*\n)?(.*?)(?=\n\[[\w ,+]+\] URL: |\Z)", block, re.S):
                url, title, text = m.groups()
                if not re.search(r"//(www\.|zhuanlan\.)?zhihu\.com/(p/|question/|pin/)|//mp\.weixin\.qq\.com/s", url):
                    continue
                text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("Content:", " ")
                p = found.setdefault(post_key(url), {"platform": "zhihu" if "zhihu" in url else "wechat", "title": title, "summary": "",
                                                     "url": url.replace("http://mp.", "https://mp.")})
                if p["title"].startswith("http"):
                    p["title"] = title
                p["summary"] = re.sub(r"\s+", " ", p["summary"] + " " + text).strip()[:20000]
    if not found:
        sys.exit("No Zhihu or WeChat results found. Run the Telem searches first.")
    stories, plan = load("stories.json"), load("plan.json")
    plan = plan.get("stories", plan)
    matched = d.strict_filter({s["id"]: list(found.values()) for s in stories if s["id"] in plan}, plan)
    for s in stories:  # alternate platforms so the first posts Claude reads are mixed
        ps = matched.get(s["id"], [])
        zh, wx = [p for p in ps if p["platform"] == "zhihu"], [p for p in ps if p["platform"] == "wechat"]
        matched[s["id"]] = [p for pair in zip(zh, wx) for p in pair] + zh[len(wx):] + wx[len(zh):]
        print(f'{len(zh):3d} zhihu {len(wx):3d} wechat  {s["title"][:70]}')
    save("posts.json", matched)
    data = [{"id": s["id"], "title": s["title"], "url": s["url"], "kind": s["kind"],
             "posts": [{"i": i, "platform": p["platform"], "title": p["title"], "summary": p["summary"][:400]} for i, p in enumerate(matched[s["id"]][:25])]}
            for s in stories if len(matched[s["id"]]) >= 2]
    save("digest_prompt.txt", d.DIGEST_PROMPT.format(topics=d.TOPICS, data=json.dumps(data, ensure_ascii=False, indent=1)))
    print(f"{len(found)} posts read, {len(data)} stories with at least 2 posts. Next: follow .work/digest_prompt.txt and save .work/digest.json")


def draft():
    stories, matched, digest = load("stories.json"), load("posts.json"), load("digest.json")
    counts = {sid: (sum(p["platform"] == "zhihu" for p in ps), sum(p["platform"] == "wechat" for p in ps)) for sid, ps in matched.items()}
    short = {sid: ps[:25] for sid, ps in matched.items()}
    now = time.gmtime()
    rows, hls, brief = d.build(stories, short, digest, time.strftime("%Y-%m-%d"), time.strftime("%Y-%m-%dT%H:%M:%SZ", now), counts, matched)
    save("draft.json", {"stories": rows, "highlights": hls, "brief": brief})
    todo = [{"i": i, "title": h["zh_title"], "text": h["_summary"]} for i, h in enumerate(hls) if not h["translation"]]
    save("to_translate.json", todo)
    print(d.TRANSLATE_PROMPT.format(data="(the list in .work/to_translate.json)"))
    print(f"{len(rows)} stories, {len(todo)} posts to translate. Save the JSON as .work/translations.json")


def finish():
    x = load("draft.json")
    rows, hls, brief = x["stories"], x["highlights"], x["brief"]
    for t in load("translations.json").get("posts", []):
        i = t.get("i")
        if isinstance(i, int) and 0 <= i < len(hls) and not hls[i]["translation"]:
            hls[i]["translation"], hls[i]["gist"] = t.get("en") or "", t.get("gist") or ""
    for h in hls:
        h.pop("_summary", None)
    rows, hls = d.no_dashes(rows), d.no_dashes(hls)
    missing = sum(not h["translation"] for h in hls)
    problems = []
    if len(rows) < 3:
        problems.append(f"only {len(rows)} stories")
    if missing > len(hls) * 0.25:
        problems.append(f"{missing} of {len(hls)} posts have no translation")
    for s in rows:
        n = sum(h["story_id"] == s["id"] for h in hls)
        if n != s["zhihu_matches"] + s["wechat_matches"]:
            problems.append(f'post count is off for {s["title"]}')
        if not all(s[k] for k in ("what", "china_says", "summary")):
            problems.append(f'missing text for {s["title"]}')
    if problems:
        sys.exit("Nothing was saved. Fix these first: " + "; ".join(problems))
    for name, obj in (("stories", rows), ("highlights", hls), ("brief", brief)):
        (d.DATA / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n")
    print(f"Saved {len(rows)} stories and {len(hls)} posts ({missing} left in Chinese only), {sum(bool(s['replies']) for s in rows)} stories with chat replies.")


if __name__ == "__main__":
    steps = {"hn": hn, "posts": posts, "draft": draft, "finish": finish}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        sys.exit("Usage: python3 scripts/weekly_claude.py hn|posts|draft|finish")
    steps[sys.argv[1]]()
