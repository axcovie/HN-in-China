#!/usr/bin/env python3
"""
Weekly edition builder for "What the Chinese internet thinks of this week's Hacker News".

(The file keeps its original name so the GitHub workflow path stays the same.)

Steps:
  1. Collect the past week's top Hacker News stories and AI launches (HN Algolia API, no key needed).
  2. Ask Claude for Chinese search terms and story-specific matching rules.
  3. Search Zhihu and WeChat through Telem (TELEM_API_KEY).
  4. Keep only posts that are about each specific story.
  5. Ask Claude to rate the reaction, summarize it and pick the best posts, then translate every post.
  6. Write site/data/stories.json, highlights.json and brief.json.

If any step fails, nothing is written, so last week's edition stays online.

Environment:
  TELEM_API_KEY      required
  ANTHROPIC_API_KEY  required
  CLAUDE_MODEL       optional, default claude-sonnet-5-5
  SITE_URL           optional, e.g. https://hn-in-china.netlify.app (makes link previews use a full image address)
"""
import concurrent.futures as cf
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
DATA = SITE / "data"
MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")
DAYS = 7  # how far back to look
TOP_N, LAUNCH_N = 40, 5
PROVIDERS = {"socialdatax_zhihu": "zhihu", "tikhub_zhihu": "zhihu", "socialdatax_wechat": "wechat"}
HEAT_SCORE = {"Hot": 4, "Moderate": 3, "Light": 2, "Quiet": 1, "None": 0}
TOPICS = ["model", "policy", "opensource", "security", "aiproduct", "devtools", "research", "science"]
AI_RX = re.compile(r"\b(AI|LLMs?|GPT[-\w.]*|Claude|Gemini|Llama|Mistral|DeepSeek|Qwen|Kimi|agents?|agentic|OpenAI|Anthropic|transformer|diffusion|inference|RAG|MCP|copilot|chatbot|neural|Grok)\b", re.I)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def http_json(url, body=None, headers=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, {"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


# 1. Hacker News ---------------------------------------------------------------
def collect_hn():
    A = "https://hn.algolia.com/api/v1/"
    since = int(time.time()) - DAYS * 86400
    top = http_json(A + f"search?tags=story&numericFilters=created_at_i>{since},points>100&hitsPerPage=1000")["hits"]
    top.sort(key=lambda h: -(h.get("points") or 0))
    launches = []
    for tag in ("show_hn", "launch_hn"):
        hits = http_json(A + f"search?tags={tag}&numericFilters=created_at_i>{since},points>5&hitsPerPage=1000")["hits"]
        launches += [h for h in hits if AI_RX.search(h.get("title") or "")]
    launches.sort(key=lambda h: -(h.get("points") or 0))

    def norm(h, kind):
        hid = h["objectID"]
        return {"id": hid, "kind": kind, "title": h.get("title") or "",
                "url": h.get("url") or f"https://news.ycombinator.com/item?id={hid}",
                "hn_url": f"https://news.ycombinator.com/item?id={hid}",
                "points": h.get("points") or 0, "comments": h.get("num_comments") or 0}

    stories = [norm(h, "top") for h in top[:TOP_N]]
    seen = {s["id"] for s in stories}
    for h in launches:
        if sum(s["kind"] == "ai_launch" for s in stories) >= LAUNCH_N:
            break
        if h["objectID"] not in seen:
            stories.append(norm(h, "ai_launch"))
            seen.add(h["objectID"])
    return stories


# Claude -----------------------------------------------------------------------
def ask_claude(prompt, max_tokens=16000):
    key = os.environ["ANTHROPIC_API_KEY"]
    body = {"model": MODEL, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]}
    for attempt in range(3):
        try:
            d = http_json("https://api.anthropic.com/v1/messages", body,
                          {"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=600)
            text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
            return parse_json(text)
        except Exception as e:  # retry network errors and malformed JSON
            log("Claude attempt", attempt + 1, "failed:", e)
            time.sleep(10 * (attempt + 1))
    raise RuntimeError("Claude did not return usable JSON")


def parse_json(text):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start = text.find("{")
    end = text.rfind("}")
    return json.loads(text[start:end + 1])


PLAN_PROMPT = """You help monitor how the Chinese internet reacts to Hacker News stories.

For each story below, write:
- "queries": 1 or 2 search terms as Chinese users would phrase them on Zhihu and WeChat (Chinese keywords plus product or people names in English, for example "Anthropic TRACE法案 开源" or "GPT-6.3 Astra"). Keep the total to about 60 queries.
- "rule": a strict matching rule so only posts about THIS specific story count. Format {{"all": [[terms], [terms]], "not": [terms]}}. A post counts only if it contains at least one term from every group in "all" and none from "not" (case insensitive). Use the story's distinctive names plus a second group about the specific event (for a release: the version number; for news: the event word, such as 去世 for a death). Do not use terms that are substrings of the story's own names in "not".

Return only JSON: {{"stories": {{"<id>": {{"queries": [...], "rule": {{...}}}}}}}}

Stories:
{stories}
"""

DIGEST_PROMPT = """You write a weekly English briefing on how the Chinese internet (Zhihu and WeChat) reacts to this week's top Hacker News stories. Readers include non-technical people.

Below are this week's stories, each with the Chinese posts found about it. Each post has an index "i".

Return only JSON in this shape:
{{
 "launch_ids": [ids of AI model or AI product launches],
 "stories": {{
  "<id>": {{
   "topic": one of {topics},
   "what": "one plain English sentence explaining what the HN story is, for a non-technical reader",
   "heat": "Hot" | "Moderate" | "Light" | "Quiet" | "None",
   "china_says": "one short sentence: China's take",
   "tone": "2 to 5 words",
   "summary": "3 to 5 sentences on the Chinese reaction",
   "highlights": [{{"i": post index, "en": "faithful English translation of the post's title", "gist": "one short sentence on what the post adds beyond its title, or an empty string"}}],
   "replies": [{{"i": post index, "zh": "a short line copied exactly from that post's title or summary", "en": "its English translation"}}]
  }}
 }}
}}

Heat is how much the Chinese internet reacts to this specific story this week: Hot = many dedicated posts and threads; Moderate = several dedicated posts; Light = a few posts; Quiet = only mentions in daily Hacker News roundups; None = nothing found.
Give 2 to 5 highlights for Hot, Moderate and Light stories, choosing varied viewpoints including any counterpoint, with the most striking post first. Only use posts that are about this specific story.
Replies appear in a chat window as China's answer to the story, right after "what". Give 1 to 3 per story. Pick lines where someone reacts with an opinion, joke, worry or question that makes sense as a direct answer to "what". Skip neutral headlines, announcements and lines that only repeat the news. "zh" must be one unbroken passage of at most 45 characters, copied character for character. If no line works, return an empty list. For stories about a death, return an empty list.
Writing rules: plain English; neutral and evenhanded, describe reactions without taking sides; attribute claims to posts; never use em dashes or en dashes (use commas, colons or separate sentences); never copy more than a short phrase of any post; for sensitive news (deaths, allegations against named people or institutions) stay factual and do not name private individuals or institutions accused of misconduct.

Data:
{data}
"""


TRANSLATE_PROMPT = """Below are Zhihu and WeChat posts about Hacker News stories. For each post return its index and:
- "en": a faithful English translation of the post's title
- "gist": one short sentence on what the post adds beyond its title, based only on the text given, or an empty string
If a title is scrambled, unreadable characters or only a web address, return "en": "" for that post.
Use plain English, stay neutral, attribute claims to the post, and never use em dashes or en dashes.

Return only JSON: {{"posts": [{{"i": 0, "en": "...", "gist": "..."}}]}}

Posts:
{data}
"""


# 3. Telem -----------------------------------------------------------------------
def telem_search(q, provider):
    body = {"user_input": {"query": q}, "search": {"providers": {"include": [provider]}, "num_results": 8}}
    d = http_json("https://router.telem.ai/v1/search", body,
                  {"Authorization": "Bearer " + os.environ["TELEM_API_KEY"]}, timeout=120)
    out = []
    for run in d.get("preprocessor_runs", []):
        for x in (run.get("output_payload") or {}).get("results", []) or []:
            if x.get("url"):
                out.append({"platform": PROVIDERS[provider], "url": x["url"].replace("http://mp.weixin.qq.com", "https://mp.weixin.qq.com"),
                            "title": x.get("title") or "", "summary": x.get("summary") or ""})
    return out


def search_all(plan):
    jobs = [(sid, q, p) for sid, s in plan.items() for q in s.get("queries", [])[:2] for p in PROVIDERS]
    results = {sid: [] for sid in plan}
    errors = 0
    with cf.ThreadPoolExecutor(8) as ex:
        futs = {ex.submit(telem_search, q, p): sid for sid, q, p in jobs}
        for f in cf.as_completed(futs):
            try:
                results[futs[f]] += f.result()
            except Exception as e:
                errors += 1
                log("Telem error:", e)
    if errors == len(jobs):
        raise RuntimeError("Every Telem call failed. Check TELEM_API_KEY and your Telem credits.")
    for sid in results:
        seen = set()
        results[sid] = [r for r in results[sid] if not (r["url"] in seen or seen.add(r["url"]))]
    log(f"Telem: {len(jobs)} calls, {errors} errors, {sum(map(len, results.values()))} unique posts")
    return results


# 4. Strict matching ---------------------------------------------------------------
def strict_filter(results, plan):
    out = {}
    for sid, rows in results.items():
        rule = plan.get(sid, {}).get("rule") or {}
        groups = [g for g in rule.get("all", []) if g]
        nots = rule.get("not", [])

        def ok(r):
            t = (r["title"] + " " + r["summary"]).lower()
            return bool(groups) and all(any(k.lower() in t for k in g) for g in groups) and not any(k.lower() in t for k in nots)
        out[sid] = [r for r in rows if ok(r)]
    return out


# 6. Output --------------------------------------------------------------------------
def squash(s):
    return re.sub(r"\s", "", s)


def clean_title(p):
    t = re.sub(r"\s*-\s*知乎$", "", p["title"]).strip()
    if not t or re.match(r"(https?://|(www|zhuanlan)\.zhihu\.com|mp\.weixin)", t):
        t = re.split(r"(?<=[。！？!?])", p["summary"].strip())[0][:60].strip()
    return t or ("知乎讨论" if p["platform"] == "zhihu" else "微信文章")


def translate_rest(hls):
    """Translate the posts the digest did not pick. A failed batch leaves those posts in Chinese only."""
    todo = [h for h in hls if not h["translation"]]
    for n in range(0, len(todo), 40):
        batch = todo[n:n + 40]
        data = [{"i": i, "title": h["zh_title"], "text": h["_summary"]} for i, h in enumerate(batch)]
        try:
            got = ask_claude(TRANSLATE_PROMPT.format(data=json.dumps(data, ensure_ascii=False)))
            for x in got.get("posts", []):
                i = x.get("i")
                if isinstance(i, int) and 0 <= i < len(batch):
                    batch[i]["translation"], batch[i]["gist"] = x.get("en") or "", x.get("gist") or ""
        except Exception as e:
            log("Translation batch skipped:", e)
    for h in hls:
        del h["_summary"]


def build(stories, matched, digest, date, collected_at, counts, everything):
    launch = set(map(str, digest.get("launch_ids", [])))
    rows, hls = [], []
    for rank, s in enumerate(stories, 1):
        d = digest.get("stories", {}).get(s["id"])
        posts = matched.get(s["id"], [])
        if not d:
            continue
        heat = d.get("heat") if d.get("heat") in HEAT_SCORE else "None"
        # Only show stories with a real reaction: at least 2 posts about this story, and more than HN roundup mentions.
        zh_n, wx_n = counts.get(s["id"], (0, 0))
        if zh_n + wx_n < 2 or heat in ("Quiet", "None"):
            continue
        picked = []
        for h in d.get("highlights", []):
            i = h.get("i")
            if isinstance(i, int) and 0 <= i < len(posts) and h.get("en"):
                picked.append((posts[i], h["en"], h.get("gist") or ""))
        if len(picked) < 2:
            continue
        replies = []
        for x in d.get("replies") or []:
            i, zh, en = x.get("i"), (x.get("zh") or "").strip(), x.get("en")
            if not (isinstance(i, int) and 0 <= i < len(posts) and zh and en):
                continue
            # Only keep lines that really appear in the post.
            if squash(zh) in squash(posts[i]["title"]) or squash(zh) in squash(posts[i]["summary"]):
                replies.append({"platform": "Zhihu" if posts[i]["platform"] == "zhihu" else "WeChat", "zh": zh, "en": en, "url": posts[i]["url"]})
        topic = d.get("topic") if d.get("topic") in TOPICS else "aiproduct"
        rows.append({"date": date, "hn_rank": rank, "id": s["id"], "section": "AI launch" if s["id"] in launch or s["kind"] == "ai_launch" else "Top story",
                     "title": s["title"], "url": s["url"], "hn_url": s["hn_url"], "points": s["points"], "comments": s["comments"],
                     "topic": topic, "what": d.get("what", ""), "china_says": d.get("china_says", ""),
                     "heat": heat, "heat_score": HEAT_SCORE[heat], "tone": d.get("tone", ""), "summary": d.get("summary", ""),
                     "zhihu_matches": zh_n, "wechat_matches": wx_n, "replies": replies[:3]})
        used = {p["url"] for p, _, _ in picked}
        picked += [(p, "", "") for p in everything.get(s["id"], []) if p["url"] not in used]  # translated later
        for p, en, gist in picked:
            hls.append({"date": date, "story_id": s["id"], "platform": "Zhihu" if p["platform"] == "zhihu" else "WeChat",
                        "zh_title": clean_title(p), "translation": en, "url": p["url"], "author": "", "gist": gist,
                        "_summary": p["summary"][:220]})
    if not rows:
        raise RuntimeError("No story had enough Chinese reaction this week; keeping last week's edition.")
    brief = [{"date": date, "collected_at": collected_at, "stories": len(rows)}]
    return rows, hls, brief


def no_dashes(obj):
    if isinstance(obj, str):
        return obj.replace(" — ", ", ").replace("—", ", ").replace(" – ", ", ").replace("–", " to ")
    if isinstance(obj, list):
        return [no_dashes(x) for x in obj]
    if isinstance(obj, dict):
        return {k: (v if k in ("title", "url", "hn_url", "zh_title", "zh") else no_dashes(v)) for k, v in obj.items()}
    return obj


def set_preview_url():
    base = os.environ.get("SITE_URL", "").rstrip("/")
    if not base:
        return
    p = SITE / "index.html"
    html = p.read_text()
    new = re.sub(r'(<meta (?:property="og:image"|name="twitter:image") content=")[^"]*(")', rf'\g<1>{base}/og.png\g<2>', html)
    if new != html:
        p.write_text(new)
        log("Link preview image set to", base + "/og.png")


def main():
    for k in ("TELEM_API_KEY", "ANTHROPIC_API_KEY"):
        if not os.environ.get(k):
            sys.exit(f"Missing {k}")
    collected_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    date = time.strftime("%Y-%m-%d", time.localtime())

    stories = collect_hn()
    log(f"HN: {len(stories)} stories")

    listing = "\n".join(f'{s["id"]} | {s["title"]} | {s["url"]}' for s in stories)
    plan = ask_claude(PLAN_PROMPT.format(stories=listing), max_tokens=16000).get("stories", {})
    plan = {sid: v for sid, v in plan.items() if any(s["id"] == sid for s in stories)}
    log(f"Plan: {sum(len(v.get('queries', [])) for v in plan.values())} queries")

    matched = strict_filter(search_all(plan), plan)
    for s in stories:
        log(f'  {len(matched.get(s["id"], [])):3d} posts  {s["title"][:70]}')

    everything = dict(matched)  # every matching post; "matched" is capped below for the digest
    counts = {sid: (sum(p["platform"] == "zhihu" for p in ps), sum(p["platform"] == "wechat" for p in ps)) for sid, ps in matched.items()}
    payload = []
    for s in stories:
        allp = matched.get(s["id"], [])
        zh = [p for p in allp if p["platform"] == "zhihu"]
        wx = [p for p in allp if p["platform"] == "wechat"]
        mixed = [p for pair in zip(zh, wx) for p in pair] + zh[len(wx):] + wx[len(zh):]
        posts = mixed[:25]  # mix both platforms, then cap what Claude reads
        matched[s["id"]] = posts
        if len(posts) < 2:
            continue  # build() never shows these, so do not spend tokens on them
        payload.append({"id": s["id"], "title": s["title"], "url": s["url"], "kind": s["kind"],
                        "posts": [{"i": i, "platform": p["platform"], "title": p["title"], "summary": p["summary"][:220]} for i, p in enumerate(posts)]})
    digest = ask_claude(DIGEST_PROMPT.format(topics=TOPICS, data=json.dumps(payload, ensure_ascii=False)), max_tokens=32000)

    rows, hls, brief = build(stories, matched, digest, date, collected_at, counts, everything)
    translate_rest(hls)
    rows, hls = no_dashes(rows), no_dashes(hls)
    DATA.mkdir(parents=True, exist_ok=True)
    for name, obj in (("stories", rows), ("highlights", hls), ("brief", brief)):
        (DATA / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=1))
    set_preview_url()
    log(f"Wrote {len(rows)} stories and {len(hls)} posts for {date}")


if __name__ == "__main__":
    main()
