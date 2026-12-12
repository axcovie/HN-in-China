# HN in China

A static website: the top Hacker News stories and AI launches, and what Zhihu and WeChat say about them, translated into English. Built with Telem Monitors (https://telem.ai).

There is no build step. The site is `index.html` plus three data files:

```
index.html
data/stories.json      one row per story (title, links, heat, summary, counts)
data/highlights.json   translated Zhihu and WeChat posts, linked to stories by story_id
data/brief.json        the edition date
```

## Deploy

Pick any one:

- **Netlify Drop:** go to https://app.netlify.com/drop and drag this whole folder onto the page. You get a live URL in seconds.
- **Vercel:** run `npx vercel` inside this folder and accept the defaults. Framework: "Other". No build command, output directory `.`
- **Cloudflare Pages:** create a project, choose "Upload assets", and upload this folder.
- **GitHub Pages:** push this folder to a repository, then go to Settings > Pages and serve from the main branch, root folder.

To preview locally, run `python3 -m http.server` in this folder and open http://localhost:8000. Opening `index.html` directly from disk will not load the data, because browsers block file reads.

## Publishing a new edition

Replace the three files in `data/` with the new ones from the pipeline (`out_stories.json`, `out_highlights.json` and `out_brief.json` from `build_data.py`, renamed), then redeploy. The page reads the files fresh on every visit, so nothing else changes.

## Story fields

`stories.json` rows: `id`, `section` ("Top story" or "AI launch"), `title`, `url`, `hn_url`, `points`, `comments`, `topic` (model, policy, opensource, security, aiproduct, devtools, research, science), `what`, `china_says`, `heat` (Hot, Moderate, Light, Quiet, None), `heat_score` (4 to 0), `tone`, `summary`, `zhihu_matches`, `wechat_matches`.
