# RemoteJobRadar

Lightweight, 2-column global remote job board pulling live listings from **5 job sources** (**Indeed**, **LinkedIn**, **Upwork**, **Greenhouse**, and **Glassdoor**) and enriching them with **free `$0` startup signals** (**Y Combinator Founders** & **OpenAI/Anthropic Alumni**) via Mindcase APIs. Built for the **Mindcase Break the Feed** contest.

- **Live:** <https://getremotejobradar.vercel.app/> (alias: <https://radar-loker-remote.vercel.app/>)
- **RSS Feed:** <https://getremotejobradar.vercel.app/feed.xml>
- **Repo:** <https://github.com/utsrale/radar-loker-remote>

## Features

- Compact 2-column app layout: 1-row sticky header (brand + search + actions), sticky left filter sidebar, and dense 2-zone job rows.
- Full-text keyword search across title, company, location, skills, category, and salary text.
- **5 job sources:** Indeed (`US`, `CA`, `DE`), LinkedIn (`US`, `EU`), Upwork (Global), Greenhouse (direct startup boards), and Glassdoor (Global Remote).
- **Startup signals (`$0` enrichment):** automatic **`YC <batch>`** and **`Ex-OpenAI` / `Ex-Anthropic`** badges plus a **`YC / AI Startup`** quick filter.
- Quick filters: **All**, **Worldwide / Upwork**, **United States**, **Europe & Canada**, **Fresh (< 3d)**, **YC / AI Startup**, **Salary listed**, **Saved**, and **Applied**.
- Local **Saved** bookmarks and **Applied** application tracker (`localStorage`), with **Copy shortlist** and **Export CSV**.
- **Salary Snapshot** dialog summarizing live estimated monthly USD pay by category and source (outliers above `$30,000/mo` excluded from sorting and stats; raw salary text stays verbatim).
- **English default** for all visitors, with optional Bahasa Indonesia toggle (`ID` / `?lang=id`).
- Local timezone formatting for refresh timestamps.
- Shareable search URLs preserving active filters (`q`, `wilayah`, `baru`, `startup`, `kategori`, `sumber`, `tipe`, `gaji`, `urut`, `lang`).
- Static **RSS 2.0 feed** (`feed.xml`) containing the 60 newest jobs.
- Vercel Web Analytics (`/_vercel/insights/script.js`), plus optional Umami Cloud via `UMAMI_WEBSITE_ID` in `index.html`.

## Architecture

Datasets are prefetched daily via GitHub Actions, so `MINDCASE_API_KEY` never touches the public browser:

```
fetch_jobs.py ──(MINDCASE_API_KEY)──> Mindcase APIs
      │                                 indeed/jobs, linkedin/jobs, upwork/jobs,
      │                                 greenhouse/jobs, glassdoor/jobs,
      │                                 ycombinator/founders-dataset ($0),
      │                                 startups/ai-lab-alumni ($0)
      ├──> data/jobs.json ──> index.html (static, zero build step)
      └──> feed.xml (RSS 2.0, 60 newest listings)
```

## Local Development

```bash
python3 -m http.server 8000      # open http://localhost:8000
python3 fetch_jobs.py --rss-only # regenerate feed.xml from data/jobs.json
python3 fetch_jobs.py            # full refresh (requires MINDCASE_API_KEY)
```

## Automated Daily Refresh & Deploy

- `.github/workflows/refresh-jobs.yml` runs daily at **23:00 UTC (06:00 WIB)** and supports manual runs (`workflow_dispatch`).
- Commits and pushes `data/jobs.json` and `feed.xml` whenever changes are detected.
- Vercel auto-redeploys on every push to `main`.

## Estimated Max Cost per Fetch

Pricing verified from Mindcase API schemas:

| Source / Dataset                    | Max volume per fetch                          | Max cost  |
|-------------------------------------|-----------------------------------------------|-----------|
| Indeed (`indeed/jobs`)              | 10 categories × 3 countries (`US`, `CA`, `DE`) × 25 | `$0.038` |
| LinkedIn (`linkedin/jobs`)          | 10 categories × (`US` 12 + `EU` 8) + flat fee       | `$0.220` |
| Upwork (`upwork/jobs`)              | 10 categories × 8 jobs                              | `$0.240` |
| Greenhouse (`greenhouse/jobs`)      | 10 direct startup boards × 8 jobs                   | `$0.200` |
| Glassdoor (`glassdoor/jobs`)        | 10 categories × 8 jobs                              | `$0.200` |
| YC Founders (`founders-dataset`)    | Full dataset (`$0/founder`)                         | `$0.000` |
| AI Lab Alumni (`ai-lab-alumni`)     | Founded companies (`$0/person`)                     | `$0.000` |
| **Total max**                       |                                                     | **~$0.90** |

Actual cost is typically lower after deduplication and remote-only filtering.

## Contest Timeline

- **Submit window:** Dec 26, 2026 – Jan 17, 2027 (11:59 PM PT) at <https://mindcase.co/break-the-feed>.
- Keep live and public until winners are announced on **Jan 25, 2027**.
