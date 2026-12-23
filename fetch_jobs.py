#!/usr/bin/env python3
"""Prefetch loker remote dari Mindcase APIs -> data/jobs.json.

Memakai helper custom.mindcase (API key tetap di Secure Vault, tidak pernah
ditulis di sini). Dataset hasil prefetch inilah yang dibaca situs statis,
jadi API key tidak pernah terekspos ke browser publik.

Biaya maksimum sekali jalan (bila semua kuota penuh):
  Indeed   8 kategori x 2 negara x 25 job x $0.00005 = $0.020
  LinkedIn 8 kategori x (20 job x $0.001 + $0.001)   = $0.168
  Upwork   8 kategori x 10 job x $0.003              = $0.240
  Total maksimum                                     ~ $0.43  (< $0.50)

Autentikasi: MINDCASE_API_KEY (mis. GitHub Actions secret), atau fallback ke
helper lokal custom.mindcase. API key tidak pernah ditulis di repo.

Usage: python3 fetch_jobs.py
"""
import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
import sys
from datetime import datetime, timezone
from pathlib import Path

API_BASE = "https://api.mindcase.co"
HELPER = Path.home() / "workspace/custom-connectors/custom.mindcase/bin/mindcase_api.py"
OUT = Path(__file__).resolve().parent / "data" / "jobs.json"

CATEGORIES = [
    ("data-analyst", "data analyst"),
    ("web-developer", "web developer"),
    ("designer", "graphic designer"),
    ("customer-support", "customer support"),
    ("virtual-assistant", "virtual assistant"),
    ("content-writer", "content writer"),
    ("digital-marketing", "digital marketing"),
    ("video-editor", "video editor"),
]

# Harga per record terverifikasi dari skema API 2026-12-23.
PRICE = {"indeed": 0.00005, "linkedin": 0.001, "upwork": 0.003}
LINKEDIN_FLAT = 0.001  # biaya flat per run LinkedIn

INDEED_PER_QUERY = 25
LINKEDIN_PER_QUERY = 20
UPWORK_PER_QUERY = 10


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


def _run_api_direct(agent, params, api_key):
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
    return extract_rows(body), extract_cost(body), None


def run_api(agent, params):
    """Panggil Mindcase via MINDCASE_API_KEY atau fallback helper lokal."""
    api_key = os.environ.get("MINDCASE_API_KEY", "").strip()
    if api_key:
        return _run_api_direct(agent, params, api_key)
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
    if lo and hi:
        return f"{cur} {lo:,}–{hi:,}".replace(",", ".")
    if lo or hi:
        return f"{cur} {(lo or hi):,}".replace(",", ".")
    budget = row.get("fixedBudget")
    if budget:
        return f"Budget tetap USD {budget:,}".replace(",", ".")
    return ""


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
        employment = {"HOURLY": "Per jam", "FIXED": "Budget tetap"}.get(
            clean(row.get("jobType")), clean(row.get("jobType")))
    elif source == "linkedin":
        location = location_text(row)
        remote_type = clean(row.get("workplaceType")).lower()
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
    for category, query in CATEGORIES:
        # Indeed ID: param remote membuat hasil kosong (terverifikasi
        # 2026-12-23), jadi pakai keyword "... remote" + saring sendiri.
        queries.append((f"indeed/ID/{category}", "indeed/jobs", {
            "keyword": f"{query} remote", "country": "ID",
            "sort": "date", "maxItems": INDEED_PER_QUERY,
        }, "indeed", category, True))
        # Indeed US: filter remote bekerja. Lokasi/eligibility ditampilkan
        # apa adanya, tanpa klaim bisa dilamar dari Indonesia.
        queries.append((f"indeed/US/{category}", "indeed/jobs", {
            "keyword": query, "country": "US", "remote": "remote",
            "sort": "date", "maxItems": INDEED_PER_QUERY,
        }, "indeed", category, False))
        # LinkedIn: tanpa locations hasil kosong (terverifikasi 2026-12-23);
        # filter remote masih meloloskan hybrid, disaring ulang di bawah.
        queries.append((f"linkedin/{category}", "linkedin/jobs", {
            "jobTitles": query, "locations": "Indonesia",
            "workplaceType": ["remote"], "maxResults": LINKEDIN_PER_QUERY,
        }, "linkedin", category, False))
        # Upwork: freelance, pada dasarnya remote.
        queries.append((f"upwork/{category}", "upwork/jobs", {
            "inputs": query, "limit": UPWORK_PER_QUERY, "sortBy": "newest",
        }, "upwork", category, False))
    return queries


def main():
    jobs, seen, stats, errors = [], set(), {}, []
    est_cost, actual_costs = 0.0, []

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
            key = job["url"].split("?")[0].lower() if job["url"] else \
                f"{job['title'].lower()}|{job['company'].lower()}|{source}"
            if key in seen:
                continue
            seen.add(key)
            jobs.append(job)
            added += 1
        return added

    queries = build_queries()
    # 4 worker paralel: 32 query sekuensial memakan ~7 menit.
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

    per_source = {}
    for job in jobs:
        per_source[job["source"]] = per_source.get(job["source"], 0) + 1

    payload = {
        "meta": {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "source": "Mindcase APIs (indeed/jobs, linkedin/jobs, upwork/jobs)",
            "total": len(jobs),
            "per_source": per_source,
            "estimated_cost_usd": round(est_cost, 4),
            "actual_cost_usd": round(sum(actual_costs), 4) if actual_costs else None,
            "queries": stats,
            "errors": errors,
        },
        "jobs": jobs,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nTotal {len(jobs)} loker unik -> {OUT}")
    print(f"Per sumber: {per_source}")
    print(f"Estimasi biaya fetch: ${est_cost:.4f}"
          + (f" (aktual dari API: ${sum(actual_costs):.4f})" if actual_costs else ""))
    if errors:
        print(f"{len(errors)} query gagal, detail di meta.errors")
    return 0 if jobs else 1


if __name__ == "__main__":
    sys.exit(main())
