#!/usr/bin/env python3
"""Prefetch global remote jobs dari Mindcase APIs -> data/jobs.json + feed.xml.

Sumber loker (5 sumber):
  - indeed/jobs      (US, CA, DE, remote=remote)
  - linkedin/jobs    (US, EU, workplaceType=remote, disaring ulang)
  - upwork/jobs      (Global freelance)
  - greenhouse/jobs  (Direct startup boards, locations=Remote)
  - glassdoor/jobs   (Global Remote, 7 hari terakhir)

Pengayaan sinyal startup gratis ($0 per record):
  - ycombinator/founders-dataset (badge YC Batch)
  - startups/ai-lab-alumni       (badge Ex-OpenAI / Ex-Anthropic Founder)

Biaya maksimum sekali jalan (bila semua kuota penuh, 10 kategori):
  Indeed     10 x 3 negara (US, CA, DE) x 25 x $0.00005 = $0.038
  LinkedIn   10 x (US 12 + EU 8) x $0.001 + $0.020 flat = $0.220
  Upwork     10 x 8 x $0.003                            = $0.240
  Greenhouse 10 boards x 8 x $0.0025                    = $0.200
  Glassdoor  10 x 8 x $0.0025                           = $0.200
  YC + AI Lab Alumni ($0 dataset)                       = $0.000
  Total maksimum                                        ~ $0.90 (aktual biasanya lebih rendah)

Autentikasi: MINDCASE_API_KEY (mis. GitHub Actions secret), atau fallback ke
helper lokal custom.mindcase. API key tidak pernah ditulis di repo.

Usage:
  python3 fetch_jobs.py              # fetch Mindcase -> data/jobs.json + feed.xml
  python3 fetch_jobs.py --clean-only # bersihkan, dedupe, tag ID & regen feed.xml
  python3 fetch_jobs.py --rss-only   # generate feed.xml dari data/jobs.json yang ada
"""
import hashlib
import html as html_lib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from email.utils import format_datetime
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

API_BASE = "https://api.mindcase.co"
HELPER = Path.home() / "workspace/custom-connectors/custom.mindcase/bin/mindcase_api.py"
OUT = Path(__file__).resolve().parent / "data" / "jobs.json"
FEED_OUT = Path(__file__).resolve().parent / "feed.xml"
SITE_URL = "https://remotejobradar.me"

CATEGORIES = [
    ("data-analyst", "data analyst"),
    ("web-developer", "web developer"),
    ("ai-engineer", "ai engineer"),
    ("product-manager", "product manager"),
    ("designer", "graphic designer"),
    ("product-designer", "product designer"),
    ("customer-support", "customer support"),
    ("virtual-assistant", "virtual assistant"),
    ("content-writer", "content writer"),
    ("digital-marketing", "digital marketing"),
    ("video-editor", "video editor"),
]

# Harga per record terverifikasi dari skema API 2026-12-23 / 2026-12-25.
PRICE = {
    "indeed": 0.00005,
    "linkedin": 0.001,
    "upwork": 0.003,
    "greenhouse": 0.0025,
    "glassdoor": 0.0025,
}
LINKEDIN_FLAT = 0.001  # biaya flat per run LinkedIn

INDEED_PER_QUERY = 15
LINKEDIN_US_PER_QUERY = 10
LINKEDIN_EU_PER_QUERY = 8
LINKEDIN_ID_PER_QUERY = 8
UPWORK_PER_QUERY = 8
GLASSDOOR_PER_QUERY = 12
GREENHOUSE_PER_BOARD = 15
MAX_JOB_AGE_DAYS = 30

SOURCE_PRIORITY = {
    "greenhouse": 5,
    "linkedin": 4,
    "glassdoor": 3,
    "indeed": 2,
    "upwork": 1,
}

GREENHOUSE_BOARDS = [
    "gitlab", "vercel", "figma", "stripe", "anthropic",
    "cloudflare", "datadog", "hubspot", "webflow", "zapier",
    "coinbase", "airtable", "brex", "gusto", "plaid",
    "retool", "scaleai", "discord",
]


def _http_json(url, api_key, payload=None, timeout=90):
    """Kirim request JSON ke Mindcase API memakai stdlib urllib."""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "User-Agent": "radar-loker-remote/1.0",
    }
    data = None
    method = "GET"
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return resp.status, json.loads(raw) if raw else {}


def _run_api_direct(agent, params, api_key, fetch_all=False):
    """Panggil Mindcase REST API langsung via MINDCASE_API_KEY."""
    url = f"{API_BASE}/v1/data/{agent}/run?wait=true"
    try:
        _status, body = _http_json(url, api_key, payload={"params": params}, timeout=90)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return [], None, f"HTTP {exc.code}: {detail}"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return [], None, f"request error: {exc}"

    deadline = time.monotonic() + 120
    while isinstance(body, dict) and body.get("status") in ("queued", "running") and body.get("job_id"):
        if time.monotonic() >= deadline:
            return [], extract_cost(body), f"job {body.get('job_id')} timeout while {body.get('status')}"
        time.sleep(2.5)
        poll_url = f"{API_BASE}/v1/jobs/{body['job_id']}/results"
        try:
            _pstatus, body = _http_json(poll_url, api_key, payload=None, timeout=60)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            return [], None, f"poll HTTP {exc.code}: {detail}"
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            return [], None, f"poll error: {exc}"

    if isinstance(body, dict) and body.get("status") in ("failed", "cancelled", "rejected_balance"):
        return [], extract_cost(body), f"job {body.get('status')}: {body.get('error') or ''}"

    if fetch_all and isinstance(body, dict) and body.get("truncated") and body.get("job_id"):
        dl_url = f"{API_BASE}/v1/jobs/{body['job_id']}/download?format=json"
        try:
            _dstatus, full_rows = _http_json(dl_url, api_key, payload=None, timeout=90)
            if isinstance(full_rows, list):
                return [r for r in full_rows if isinstance(r, dict)], extract_cost(body), None
        except Exception:
            pass

    return extract_rows(body), extract_cost(body), None


def run_api(agent, params, fetch_all=False):
    """Panggil Mindcase via MINDCASE_API_KEY atau fallback helper lokal."""
    api_key = os.environ.get("MINDCASE_API_KEY", "").strip()
    if api_key:
        return _run_api_direct(agent, params, api_key, fetch_all=fetch_all)
    if not HELPER.exists():
        return [], None, f"MINDCASE_API_KEY belum diset dan helper tidak ditemukan: {HELPER}"
    proc = subprocess.run(
        [sys.executable, str(HELPER), "run", agent, json.dumps(params)],
        capture_output=True, text=True, timeout=180,
    )
    if proc.returncode != 0:
        return [], None, f"helper exit {proc.returncode}: {proc.stderr.strip()[:300]}"
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return [], None, f"output bukan JSON: {proc.stdout[:300]}"
    if payload.get("http") != 200:
        return [], None, f"HTTP {payload.get('http')}: {json.dumps(payload.get('body'))[:300]}"
    body = payload.get("body") or {}
    return extract_rows(body), extract_cost(body), None


def extract_rows(body):
    """Cari daftar baris hasil di berbagai bentuk respons yang mungkin."""
    if isinstance(body, list):
        return [r for r in body if isinstance(r, dict)]
    if not isinstance(body, dict):
        return []
    for key in ("rows", "results", "data", "records", "items", "jobs", "output"):
        val = body.get(key)
        if isinstance(val, list) and val and isinstance(val[0], dict):
            return val
        if isinstance(val, dict):
            rows = extract_rows(val)
            if rows:
                return rows
    # Fallback: daftar dict terbesar di level mana pun (terbatas).
    best = []

    def walk(node, depth=0):
        nonlocal best
        if depth > 4:
            return
        if isinstance(node, list):
            dicts = [r for r in node if isinstance(r, dict)]
            if len(dicts) > len(best) and any("jobTitle" in r or "title" in r for r in dicts):
                best = dicts
            for item in node[:5]:
                walk(item, depth + 1)
        elif isinstance(node, dict):
            for val in node.values():
                walk(val, depth + 1)

    walk(body)
    return best


def extract_cost(body):
    """Ambil biaya aktual bila respons menyertakannya."""
    if not isinstance(body, dict):
        return None
    for key in ("usd_charged",):  # satu-satunya field biaya aktual yang terverifikasi
        val = body.get(key)
        if isinstance(val, (int, float)):
            return float(val)
    for val in body.values():
        if isinstance(val, dict):
            found = extract_cost(val)
            if found is not None:
                return found
    return None


def clean(value):
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def clean_description(row, max_len=1400):
    raw = ""
    for k in ("description", "jobDescription", "descriptionText", "job_description", "snippet", "summary"):
        val = row.get(k)
        if isinstance(val, str) and val.strip():
            raw = val
            break
    if not raw:
        return ""
    s = re.sub(r"(?i)<\s*br\s*/?\s*>", "\n", raw)
    s = re.sub(r"(?i)</\s*(p|div|li|h[1-6]|tr)\s*>", "\n", s)
    s = re.sub(r"(?i)<\s*li[^>]*>", "\n- ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html_lib.unescape(s)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in s.split("\n")]
    out = "\n".join(ln for ln in lines if ln)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    if len(out) > max_len:
        cut = out.rfind(" ", 0, max_len)
        out = (out[:cut] if cut > max_len // 2 else out[:max_len]).rstrip(" ,.;:-") + "..."
    return out


def as_list(value):
    if isinstance(value, list):
        out = []
        for v in value:
            if isinstance(v, dict):  # Upwork: {"skill": "..."}
                v = v.get("skill") or v.get("name") or ""
            if clean(v):
                out.append(clean(v))
        return out
    if isinstance(value, str) and value.strip():
        return [clean(v) for v in re.split(r"[,;]", value) if clean(v)]
    return []


def salary_text(row):
    text = clean(row.get("salaryText"))
    if text:
        return text
    lo, hi = row.get("salaryMin"), row.get("salaryMax")
    cur = clean(row.get("salaryCurrency")) or "USD"
    period = clean(row.get("salaryPeriod")).lower()
    suffix = f" / {period}" if period else ""
    if lo and hi:
        return f"{cur} {lo:,}-{hi:,}{suffix}"
    if lo or hi:
        return f"{cur} {(lo or hi):,}{suffix}"
    budget = row.get("fixedBudget")
    if budget:
        return f"Fixed USD {budget:,}"
    return ""


COMPANY_SUFFIX_RE = re.compile(
    r"\b(inc|incorporated|llc|ltd|limited|corp|corporation|co|company|technologies|technology|tech|labs|lab|group|pte)\b\.?",
    re.I,
)


def norm_company(name):
    if not name:
        return ""
    s = COMPANY_SUFFIX_RE.sub("", str(name).lower())
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s.strip()


def norm_title(title):
    if not title:
        return ""
    s = re.sub(r"[^a-z0-9]+", " ", str(title).lower())
    return re.sub(r"\s+", " ", s).strip()


NON_TARGET_TITLE_RE = re.compile(
    r"\b(account executive|business development|bdr|sdr|sales rep|enterprise sales|"
    r"commercial sales|sales manager|sales director|recruiter|talent acquisition|"
    r"human resources|legal counsel|attorney|paralegal|registered nurse|physician|"
    r"therapist|accountant|bookkeeper|tax manager|payroll)\b",
    re.I,
)

ID_LOC_RE = re.compile(
    r"\b(indonesia|jakarta|bandung|surabaya|bali|yogyakarta|jogja|semarang|"
    r"medan|tangerang|bekasi|depok|bogor)\b",
    re.I,
)

APAC_LOC_RE = re.compile(
    r"\b(apac|asia|southeast asia|singapore|malaysia|philippines|vietnam|"
    r"thailand|australia|utc\+[6789]|gmt\+[6789]|wib|wita|wit)\b",
    re.I,
)

WW_LOC_RE = re.compile(
    r"\b(worldwide|global|anywhere|work from anywhere|distributed|everywhere|international)\b",
    re.I,
)

RESTRICTED_REGION_RE = re.compile(
    r"\b(united states|usa|u\.s\.|canada|germany|deutschland|uk|united kingdom|"
    r"france|spain|netherlands|poland|italy|sweden|ireland|switzerland|europe|"
    r"emea|north america|latam|mexico|colombia|brazil)\b|,\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\b",
    re.I,
)

HYBRID_ONLY_RE = re.compile(r"\b(hybrid|in-office|on-site|onsite)\b", re.I)


def classify_id_eligibility(job):
    loc = clean(job.get("location"))
    src = clean(job.get("source")).lower()
    if ID_LOC_RE.search(loc):
        return "indonesia"
    if src == "upwork":
        return "worldwide"
    if (WW_LOC_RE.search(loc) or loc.lower() == "remote") and not RESTRICTED_REGION_RE.search(loc):
        return "worldwide"
    if APAC_LOC_RE.search(loc) and not HYBRID_ONLY_RE.search(loc):
        return "apac"
    return ""


def infer_category(title, department=""):
    hay = f"{title} {department}".lower()
    rules = [
        ("ai-engineer", ("ai ", " ai", "machine learning", "ml ", "llm", "genai", "deep learning", "nlp", "research scientist", "applied scientist")),
        ("data-analyst", ("data analyst", "analytics", "business intelligence", "data scientist", "data engineer", "bi ")),
        ("product-manager", ("product manager", "product owner", "product lead", "product management")),
        ("product-designer", ("product designer", "product design", "ux designer", "ui designer", "ui/ux", "ux/ui", "user experience", "user interface", "interaction designer", "design engineer")),
        ("designer", ("designer", "brand design", "graphic design", "illustrator", "visual designer")),
        ("customer-support", ("support", "customer success", "helpdesk", "technical account", "client service")),
        ("virtual-assistant", ("virtual assistant", "executive assistant", "admin assistant", "operations coordinator")),
        ("content-writer", ("writer", "copywriter", "editor", "content ", "technical writing", "documentation")),
        ("digital-marketing", ("marketing", "seo", "growth", "paid social", "demand gen", "social media", "communications")),
        ("video-editor", ("video", "motion", "multimedia", "animator")),
        ("web-developer", (
            "developer", "engineer", "frontend", "front-end", "backend", "back-end",
            "full stack", "fullstack", "software", "devops", "sre", "site reliability",
            "qa ", "quality assurance", "security", "platform", "infrastructure", "web ",
            "react", "node", "typescript", "javascript", "python", "ruby", "golang",
            "java", "ios", "android", "mobile", "cloud", "architect", "systems",
        )),
    ]
    for cat, kws in rules:
        if any(kw in hay for kw in kws):
            return cat
    return None


def is_fresh_enough(job, now_dt=None):
    now_dt = now_dt or datetime.now(timezone.utc)
    dt = _parse_posted_dt(job.get("posted"), now_dt=now_dt)
    if dt is None:
        return job.get("source") in ("upwork", "glassdoor")
    return (now_dt - dt).days <= MAX_JOB_AGE_DAYS


def _job_score(job, now_dt):
    score = SOURCE_PRIORITY.get(job.get("source"), 0)
    if clean(job.get("salary_text")):
        score += 4
    if job.get("yc_batch") or job.get("ai_lab_alumni"):
        score += 3
    dt = _parse_posted_dt(job.get("posted"), now_dt=now_dt)
    ts = dt.timestamp() if dt else 0.0
    return (score, ts)


def dedupe_jobs(jobs, now_dt=None):
    now_dt = now_dt or datetime.now(timezone.utc)
    by_url = {}
    url_order = []
    for job in jobs:
        ukey = job["url"].split("?")[0].lower() if clean(job.get("url")) else ""
        if ukey:
            if ukey in by_url:
                if _job_score(job, now_dt) > _job_score(by_url[ukey], now_dt):
                    by_url[ukey] = job
            else:
                by_url[ukey] = job
                url_order.append(ukey)
        else:
            url_order.append(job)

    candidates = [by_url[k] if isinstance(k, str) else k for k in url_order]
    by_tc = {}
    for job in candidates:
        nt = norm_title(job.get("title"))
        nc = norm_company(job.get("company"))
        if nc:
            tckey = ("tc", nt, nc)
        else:
            tckey = ("ts", nt, clean(job.get("source")).lower())
        if tckey in by_tc:
            if _job_score(job, now_dt) > _job_score(by_tc[tckey], now_dt):
                by_tc[tckey] = job
        else:
            by_tc[tckey] = job
    return list(by_tc.values())


def clean_and_enrich_job(job, now_dt=None):
    title = clean(job.get("title"))
    if not title:
        return None
    src = clean(job.get("source")).lower()
    inferred = infer_category(title, job.get("employment_type", ""))
    if src == "greenhouse":
        if inferred is None:
            return None
        job["category"] = inferred
    if NON_TARGET_TITLE_RE.search(title):
        if job.get("category") == "web-developer" or inferred is None:
            return None
    if not is_fresh_enough(job, now_dt=now_dt):
        return None
    job["id_eligibility"] = classify_id_eligibility(job)
    return job


def load_startup_signals():
    """Muat sinyal startup gratis ($0): YC Founders & OpenAI/Anthropic Alumni."""
    yc_map, alumni_map = {}, {}
    try:
        rows, _cost, err = run_api("ycombinator/founders-dataset", {}, fetch_all=True)
        if not err:
            for r in rows:
                key = norm_company(r.get("currentCompany"))
                if len(key) >= 3 and key not in yc_map:
                    batch = clean(r.get("companyBatch"))
                    url = clean(r.get("ycUrl") or r.get("companyWebsite"))
                    if batch:
                        yc_map[key] = {"batch": batch, "url": url}
            print(f"  signal/yc: {len(yc_map)} perusahaan dimuat ($0)", flush=True)
        else:
            print(f"  ! signal/yc dilewati: {err}", flush=True)
    except Exception as exc:
        print(f"  ! signal/yc error: {exc}", flush=True)

    try:
        rows, _cost, err = run_api("startups/ai-lab-alumni", {"doingNow": ["founded a company"]}, fetch_all=True)
        if not err:
            for r in rows:
                key = norm_company(r.get("foundedCompany") or r.get("currentCompany"))
                lab = clean(r.get("lab"))
                if len(key) >= 3 and lab and key not in alumni_map:
                    alumni_map[key] = {"lab": lab, "founder": clean(r.get("name"))}
            print(f"  signal/ai-lab-alumni: {len(alumni_map)} perusahaan dimuat ($0)", flush=True)
        else:
            print(f"  ! signal/ai-lab-alumni dilewati: {err}", flush=True)
    except Exception as exc:
        print(f"  ! signal/ai-lab-alumni error: {exc}", flush=True)

    return yc_map, alumni_map


def location_text(row, fallback=""):
    parts = [clean(row.get(k)) for k in ("city", "state", "country")]
    parts = [p for p in parts if p]
    # Hindari pengulangan seperti "Jakarta, Jakarta".
    deduped = []
    for p in parts:
        if p.lower() not in [d.lower() for d in deduped]:
            deduped.append(p)
    return ", ".join(deduped) or fallback


def make_id(source, url, title, company):
    basis = url or f"{title}|{company}"
    return f"{source}-{hashlib.sha1(basis.encode()).hexdigest()[:12]}"


def normalize(row, source, category):
    title = clean(row.get("jobTitle") or row.get("title"))
    if not title:
        return None
    company = clean(row.get("companyName") or row.get("company"))
    url = clean(row.get("applyUrl") or row.get("jobUrl") or row.get("url"))
    if source == "upwork":
        location = location_text(row, "Remote (Upwork)")
        remote_type = "remote"
        employment = {"HOURLY": "Hourly", "FIXED": "Fixed price"}.get(
            clean(row.get("jobType")), clean(row.get("jobType")))
    elif source == "linkedin":
        location = location_text(row)
        remote_type = clean(row.get("workplaceType")).lower()
        employment = clean(row.get("employmentType"))
    elif source == "greenhouse":
        location = clean(row.get("location")) or "Remote"
        remote_type = "remote" if (row.get("remoteAllowed") or "remote" in location.lower()) else "other"
        employment = clean(row.get("department"))
        category = category or infer_category(title, employment)
        if not category:
            return None
    elif source == "glassdoor":
        location = clean(row.get("location")) or location_text(row, "Remote")
        remote_type = "remote"
        employment = clean(row.get("employmentType"))
    else:  # indeed
        location = location_text(row)
        remote_type = clean(row.get("workplaceType")).lower() or "remote"
        employment = clean(row.get("employmentType"))
    if isinstance(row.get("employmentType"), list):
        employment = ", ".join(as_list(row.get("employmentType")))
    employment = employment.replace("_", "-").title().replace("Full-Time", "Full-time").replace("Part-Time", "Part-time") if employment.islower() or "_" in employment else employment
    return {
        "id": make_id(source, url, title, company),
        "title": title,
        "company": company,
        "source": source,
        "location": location,
        "remote_type": remote_type,
        "salary_text": salary_text(row),
        "employment_type": employment,
        "posted": clean(row.get("posted") or row.get("postedDate") or row.get("datePosted")),
        "url": url,
        "skills": as_list(row.get("skills"))[:8],
        "description": clean_description(row),
        "category": category,
    }



REMOTE_HINT = re.compile(r"remote|wfh|work from home|kerja dari rumah", re.I)


def is_remoteish(row):
    """Indeed ID tidak mengisi workplaceType; pakai petunjuk kota/judul."""
    if clean(row.get("workplaceType")).lower() == "remote":
        return True
    if clean(row.get("city")).lower() == "remote":
        return True
    return bool(REMOTE_HINT.search(clean(row.get("jobTitle"))))


def build_queries():
    """Daftar (label, agent, params, source, category, saring_remote)."""
    queries = []
    # Greenhouse: direct startup boards (batch tunggal)
    queries.append(("greenhouse/remote", "greenhouse/jobs", {
        "boards": GREENHOUSE_BOARDS,
        "locations": ["Remote"],
        "maxJobsPerBoard": GREENHOUSE_PER_BOARD,
    }, "greenhouse", "", False))

    for category, query in CATEGORIES:
        # Indeed global: US, Canada, Germany, Indonesia (UK kurang stabil di upstream Mindcase).
        for country in ("US", "CA", "DE", "ID"):
            queries.append((f"indeed/{country}/{category}", "indeed/jobs", {
                "keyword": query, "country": country, "remote": "remote",
                "sort": "date", "maxItems": INDEED_PER_QUERY,
            }, "indeed", category, country == "ID"))
        # LinkedIn global: United States, European Union, Indonesia; filter remote masih
        # meloloskan hybrid, jadi disaring ulang di add_rows().
        queries.append((f"linkedin/US/{category}", "linkedin/jobs", {
            "jobTitles": query, "locations": "United States",
            "workplaceType": ["remote"], "maxResults": LINKEDIN_US_PER_QUERY,
        }, "linkedin", category, False))
        queries.append((f"linkedin/EU/{category}", "linkedin/jobs", {
            "jobTitles": query, "locations": "European Union",
            "workplaceType": ["remote"], "maxResults": LINKEDIN_EU_PER_QUERY,
        }, "linkedin", category, False))
        queries.append((f"linkedin/ID/{category}", "linkedin/jobs", {
            "jobTitles": query, "locations": "Indonesia",
            "workplaceType": ["remote"], "maxResults": LINKEDIN_ID_PER_QUERY,
        }, "linkedin", category, False))
        # Glassdoor global: Remote, 7 hari terakhir
        queries.append((f"glassdoor/{category}", "glassdoor/jobs", {
            "query": query, "location": "Remote",
            "postedWithinDays": "7", "maxResults": GLASSDOOR_PER_QUERY,
        }, "glassdoor", category, False))
        # Upwork: global freelance, pada dasarnya remote.
        queries.append((f"upwork/{category}", "upwork/jobs", {
            "inputs": query, "limit": UPWORK_PER_QUERY, "sortBy": "newest",
        }, "upwork", category, False))
    return queries


def _parse_posted_dt(raw, now_dt=None):
    text = clean(raw)
    if not text:
        return None
    low = text.lower()
    now_dt = now_dt or datetime.now(timezone.utc)
    if low in ("today", "just now", "baru"):
        return now_dt
    if low in ("yesterday", "kemarin"):
        return now_dt - timedelta(days=1)
    rel = re.search(r"(\d+)\s*(min|hour|jam|day|hari|week|minggu|month|bulan)", low)
    if rel and not re.match(r"^\d{4}-\d{2}-\d{2}", low):
        n = int(rel.group(1))
        u = rel.group(2)
        if u in ("min",):
            return now_dt - timedelta(minutes=n)
        if u in ("hour", "jam"):
            return now_dt - timedelta(hours=n)
        if u in ("day", "hari"):
            return now_dt - timedelta(days=n)
        if u in ("week", "minggu"):
            return now_dt - timedelta(weeks=n)
        return now_dt - timedelta(days=30 * n)
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            dt = datetime.strptime(text, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def write_rss(jobs, fetched_at_iso=None, limit=60):
    """Tulis RSS 2.0 statis (feed.xml) berisi loker terbaru."""
    now_dt = _parse_posted_dt(fetched_at_iso) or datetime.now(timezone.utc)
    sorted_jobs = sorted(
        jobs,
        key=lambda j: _parse_posted_dt(j.get("posted")) or datetime(1970, 1, 1, tzinfo=timezone.utc),
        reverse=True,
    )[:limit]

    items = []
    for j in sorted_jobs:
        title = j.get("title") or "Remote job"
        url = j.get("url") or f"{SITE_URL}/"
        guid = j.get("id") or url
        company = clean(j.get("company"))
        location = clean(j.get("location"))
        salary = clean(j.get("salary_text"))
        source = clean(j.get("source")).title()
        category = clean(j.get("category"))
        parts = [p for p in (company, location, source, salary) if p]
        desc = " | ".join(parts)
        pub_dt = _parse_posted_dt(j.get("posted")) or now_dt
        items.append(
            "    <item>\n"
            f"      <title>{xml_escape(title)}</title>\n"
            f"      <link>{xml_escape(url)}</link>\n"
            f"      <guid isPermaLink=\"false\">{xml_escape(guid)}</guid>\n"
            f"      <pubDate>{format_datetime(pub_dt)}</pubDate>\n"
            f"      <category>{xml_escape(category)}</category>\n"
            f"      <description>{xml_escape(desc)}</description>\n"
            "    </item>"
        )

    rss = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">\n'
        "  <channel>\n"
        "    <title>RemoteJobRadar: Latest Remote Jobs</title>\n"
        f"    <link>{SITE_URL}/</link>\n"
        "    <description>Latest remote jobs from Indeed, LinkedIn, and Upwork, refreshed daily.</description>\n"
        "    <language>en</language>\n"
        f"    <lastBuildDate>{format_datetime(now_dt)}</lastBuildDate>\n"
        f'    <atom:link href="{SITE_URL}/feed.xml" rel="self" type="application/rss+xml"/>\n'
        + "\n".join(items)
        + "\n  </channel>\n</rss>\n"
    )
    FEED_OUT.write_text(rss, encoding="utf-8")
    print(f"RSS {len(sorted_jobs)} item -> {FEED_OUT}")


def main():
    if "--rss-only" in sys.argv[1:]:
        if not OUT.exists():
            print(f"Data tidak ditemukan: {OUT}")
            return 1
        data = json.loads(OUT.read_text(encoding="utf-8"))
        write_rss(data.get("jobs", []), (data.get("meta") or {}).get("fetched_at"))
        return 0

    if "--clean-only" in sys.argv[1:]:
        if not OUT.exists():
            print(f"Data tidak ditemukan: {OUT}")
            return 1
        now_dt = datetime.now(timezone.utc)
        data = json.loads(OUT.read_text(encoding="utf-8"))
        raw_jobs = data.get("jobs", [])
        cleaned = []
        for j in raw_jobs:
            res = clean_and_enrich_job(dict(j), now_dt=now_dt)
            if res is not None:
                cleaned.append(res)
        jobs = dedupe_jobs(cleaned, now_dt=now_dt)
        per_source = {}
        id_friendly_count = 0
        for j in jobs:
            per_source[j["source"]] = per_source.get(j["source"], 0) + 1
            if j.get("id_eligibility"):
                id_friendly_count += 1
        meta = dict(data.get("meta") or {})
        meta["total"] = len(jobs)
        meta["per_source"] = per_source
        meta["id_friendly_count"] = id_friendly_count
        meta["with_description"] = sum(1 for j in jobs if clean(j.get("description")))
        meta["cleaned_at"] = now_dt.isoformat()
        payload = {"meta": meta, "jobs": jobs}
        OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        write_rss(jobs, meta.get("fetched_at") or meta["cleaned_at"])
        print(f"Cleaned: {len(raw_jobs)} -> {len(jobs)} loker unik (<= {MAX_JOB_AGE_DAYS} hari)")
        print(f"Per sumber: {per_source}")
        print(f"Bisa dari Indonesia (id/worldwide/apac): {id_friendly_count}")
        return 0

    jobs, seen, stats, errors = [], set(), {}, []
    est_cost, actual_costs = 0.0, []
    now_dt = datetime.now(timezone.utc)

    def add_rows(rows, source, category, saring_remote):
        added = 0
        for row in rows:
            if saring_remote and not is_remoteish(row):
                continue
            job = normalize(row, source, category)
            if not job:
                continue
            if source == "linkedin" and job["remote_type"] != "remote":
                continue
            job = clean_and_enrich_job(job, now_dt=now_dt)
            if not job:
                continue
            key = job["url"].split("?")[0].lower() if job["url"] else \
                f"{job['title'].lower()}|{job['company'].lower()}|{source}"
            if key in seen:
                continue
            seen.add(key)
            jobs.append(job)
            added += 1
        return added

    queries = build_queries()
    # 4 worker paralel: query sekuensial memakan waktu lama.
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda q: run_api(q[1], q[2]), queries))

    for (label, _agent, _params, source, category, saring), (rows, cost, err) in zip(queries, results):
        if err:
            errors.append(f"{label}: {err}")
            print(f"  ! {label}: {err}", flush=True)
            continue
        est_cost += len(rows) * PRICE[source] + (LINKEDIN_FLAT if source == "linkedin" else 0)
        if cost is not None:
            actual_costs.append(cost)
        n = add_rows(rows, source, category, saring)
        stats[label] = {"rows": len(rows), "kept": n}
        print(f"  {label}: {len(rows)} baris, {n} disimpan", flush=True)

    yc_map, alumni_map = load_startup_signals()
    yc_hits = 0
    alumni_hits = 0
    for job in jobs:
        key = norm_company(job.get("company"))
        if key and key in yc_map:
            job["yc_batch"] = yc_map[key]["batch"]
            if yc_map[key].get("url"):
                job["yc_url"] = yc_map[key]["url"]
            yc_hits += 1
        if key and key in alumni_map:
            job["ai_lab_alumni"] = alumni_map[key]["lab"]
            alumni_hits += 1

    jobs = dedupe_jobs(jobs, now_dt=now_dt)

    per_source = {}
    id_friendly_count = 0
    for job in jobs:
        per_source[job["source"]] = per_source.get(job["source"], 0) + 1
        if job.get("id_eligibility"):
            id_friendly_count += 1

    payload = {
        "meta": {
            "fetched_at": now_dt.isoformat(),
            "source": "Mindcase APIs (indeed/jobs, linkedin/jobs, upwork/jobs, greenhouse/jobs, glassdoor/jobs, ycombinator/founders-dataset, startups/ai-lab-alumni)",
            "total": len(jobs),
            "per_source": per_source,
            "id_friendly_count": id_friendly_count,
            "with_description": sum(1 for j in jobs if clean(j.get("description"))),
            "yc_matches": yc_hits,
            "ai_lab_alumni_matches": alumni_hits,
            "estimated_cost_usd": round(est_cost, 4),
            "actual_cost_usd": round(sum(actual_costs), 4) if actual_costs else None,
            "queries": stats,
            "errors": errors,
        },
        "jobs": jobs,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    write_rss(jobs, payload["meta"]["fetched_at"])
    print(f"\nTotal {len(jobs)} loker unik -> {OUT}")
    print(f"Per sumber: {per_source}")
    print(f"Estimasi biaya fetch: ${est_cost:.4f}"
          + (f" (aktual dari API: ${sum(actual_costs):.4f})" if actual_costs else ""))
    if errors:
        print(f"{len(errors)} query gagal, detail di meta.errors")
    return 0 if jobs else 1


if __name__ == "__main__":
    sys.exit(main())
