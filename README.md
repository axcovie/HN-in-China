# HN in China

What the Chinese internet thinks of this week's Hacker News. Built with Telem Monitors (https://telem.ai).

Every Monday morning a GitHub Action collects the top Hacker News stories and AI launches of the past seven days, searches Zhihu and WeChat through Telem, has Claude summarize and translate the reaction, and saves new data files. Netlify sees the change and redeploys the site within a minute.

```
site/                      the website Netlify serves
  index.html
  data/                    this week's edition (rewritten every Monday)
  favicon.svg, og.png ...  icons and link preview image
scripts/daily.py           builds each week's edition
.github/workflows/daily.yml  runs daily.py every Monday, then saves the result
netlify.toml               tells Netlify to serve the site folder
```

The two files named `daily` now run weekly. They keep their names so that uploading this folder over an older copy replaces the daily job instead of adding a second one.

## Two ways to update it each week

- **Claude scheduled task (in use).** Every Monday a Claude cloud session follows `scripts/WEEKLY.md`, searches through the Telem connector, and pushes new files to `site/data`. It needs no API keys or GitHub secrets. Manage it at https://claude.ai/code/routines.
- **GitHub Action (off).** `.github/workflows/daily.yml` does the same with an Anthropic API key and a Telem key. The setup below is for this option; steps 2 and 4 apply to both. Its timer is commented out so the two do not clash.

## One time setup (about 20 minutes)

### 1. Get an Anthropic API key
Go to https://console.anthropic.com, open Settings > API Keys, and create a key. Add a payment method under Billing. Each weekly run makes two Claude calls.

### 2. Put this folder on GitHub
Create a new repository at https://github.com/new (private is fine). On the empty repository page, click "uploading an existing file" and drag in everything from this folder, including the `.github` folder.

On a Mac, `.github` is hidden in Finder. Press Cmd + Shift + . (period) to show hidden files before dragging. On Windows, turn on View > Show > Hidden items.

Check afterwards that the repository has `.github/workflows/daily.yml`. Without it nothing runs.

### 3. Add your two keys as secrets
In the repository: Settings > Secrets and variables > Actions > New repository secret. Add:

| Name | Value |
|---|---|
| `TELEM_API_KEY` | your Telem key from https://app.telem.ai |
| `ANTHROPIC_API_KEY` | the key from step 1 |

Secrets are encrypted. Nobody, including you, can read them back from GitHub, and they never appear in the site or the logs.

### 4. Connect Netlify
At https://app.netlify.com choose Add new site > Import an existing project > GitHub, and pick the repository. Netlify reads `netlify.toml`, so leave the build settings as they are and click Deploy. Note your site address, for example `https://hn-in-china.netlify.app`. You can rename it or add your own domain under Site configuration > Domain management.

### 5. Tell the Action your site address
Back in GitHub: Settings > Secrets and variables > Actions > Variables tab > New repository variable. Name `SITE_URL`, value your Netlify address with no slash at the end. Link previews on LinkedIn, Slack and other sites need a full image address. Netlify fills it in by itself on each deploy; set this if you host the site elsewhere or want to fix it to one domain.

### 6. Run it once by hand
Go to the Actions tab. If GitHub asks, click to enable workflows. Choose "Weekly edition" > Run workflow. A run takes a few minutes. When it shows a green check, Netlify redeploys and the site shows a fresh edition.

From then on it runs by itself every Monday at 5:13 AM Pacific (6:13 AM during daylight saving time).

## Changing things

- **Run time:** edit the `cron` line in `.github/workflows/daily.yml`. It is in UTC, and the last number is the weekday (1 is Monday).
- **Days covered:** `DAYS` near the top of `scripts/daily.py` (default 7).
- **Number of stories:** `TOP_N` and `LAUNCH_N` near the top of `scripts/daily.py`.
- **Claude model:** add a repository variable `CLAUDE_MODEL` (default `claude-sonnet-5-5`).
- **Which stories appear:** a story is shown only if at least two Zhihu or WeChat posts are about that specific story, and the reaction is more than mentions in daily Hacker News roundups.

## If something goes wrong

- **Red X in Actions:** open the run and read the "Build this week's edition" step. If the script fails, it writes nothing, so last week's edition stays online.
- **"Every Telem call failed":** the Telem key is wrong or out of credits. Check https://app.telem.ai.
- **"Missing ANTHROPIC_API_KEY" or 401 errors:** recheck the secret names in step 3. They must match exactly.
- **Push refused (403):** Settings > Actions > General > Workflow permissions > choose "Read and write permissions".
- **Site did not change:** in Netlify, check Deploys. Each Monday's commit, "Weekly edition YYYY-MM-DD", should trigger one.

## Costs

Each run makes up to about 180 Telem searches (two Zhihu providers and one WeChat provider) and a handful of Claude calls (two for the edition, plus one for every 40 posts to translate). See your usage at https://app.telem.ai and https://console.anthropic.com. GitHub Actions and Netlify's free plans cover the rest.

## Running it on your own computer

```
export TELEM_API_KEY=...  ANTHROPIC_API_KEY=...
python3 scripts/daily.py
cd site && python3 -m http.server   # then open http://localhost:8000
```
