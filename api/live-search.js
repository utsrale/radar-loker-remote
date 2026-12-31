"use strict";

const crypto = require("crypto");
const { saveLiveJobs } = require("./_jobs-store");

const API_BASE = "https://api.mindcase.co";
const CACHE_TTL_MS = 60 * 60 * 1000; // 1 hour
const CACHE_MAX_ENTRIES = 200;
const DAILY_LIMIT = 200;
const IP_WINDOW_MS = 60 * 1000; // 1 minute
const IP_MAX_REQUESTS = 6;
const API_TIMEOUT_MS = 25000;

const keywordCache = new Map();
const ipHits = new Map();
let dailyDate = "";
let dailyCalls = 0;

function utcDateKey(nowMs) {
  return new Date(nowMs).toISOString().slice(0, 10);
}

function getClientIp(req) {
  const fwd = req.headers && req.headers["x-forwarded-for"];
  if (typeof fwd === "string" && fwd.trim()) {
    return fwd.split(",")[0].trim();
  }
  if (Array.isArray(fwd) && fwd.length) {
    return String(fwd[0]).split(",")[0].trim();
  }
  const realIp = req.headers && req.headers["x-real-ip"];
  if (typeof realIp === "string" && realIp.trim()) {
    return realIp.trim();
  }
  return (req.socket && req.socket.remoteAddress) || "unknown";
}

function checkIpRateLimit(ip, nowMs) {
  if (ipHits.size > 500) {
    for (const [k, list] of ipHits.entries()) {
      const fresh = list.filter((ts) => nowMs - ts < IP_WINDOW_MS);
      if (fresh.length) ipHits.set(k, fresh);
      else ipHits.delete(k);
    }
  }
  const prev = (ipHits.get(ip) || []).filter((ts) => nowMs - ts < IP_WINDOW_MS);
  if (prev.length >= IP_MAX_REQUESTS) {
    const oldest = prev[0];
    const retryAfterSec = Math.max(1, Math.ceil((IP_WINDOW_MS - (nowMs - oldest)) / 1000));
    return { allowed: false, retryAfterSec };
  }
  prev.push(nowMs);
  ipHits.set(ip, prev);
  return { allowed: true, retryAfterSec: 0 };
}

function getCachedKeyword(cacheKey, nowMs) {
  const entry = keywordCache.get(cacheKey);
  if (!entry) return null;
  if (nowMs - entry.storedAt >= CACHE_TTL_MS) {
    keywordCache.delete(cacheKey);
    return null;
  }
  return entry.payload;
}

function setCachedKeyword(cacheKey, payload, nowMs) {
  for (const [k, entry] of keywordCache.entries()) {
    if (nowMs - entry.storedAt >= CACHE_TTL_MS) {
      keywordCache.delete(k);
    }
  }
  while (keywordCache.size >= CACHE_MAX_ENTRIES) {
    const oldestKey = keywordCache.keys().next().value;
    if (oldestKey === undefined) break;
    keywordCache.delete(oldestKey);
  }
  keywordCache.set(cacheKey, { storedAt: nowMs, payload });
}

function clean(value) {
  if (value === null || value === undefined) return "";
  return String(value).replace(/\s+/g, " ").trim();
}

function decodeHtmlEntities(str) {
  const named = {
    amp: "&",
    lt: "<",
    gt: ">",
    quot: '"',
    apos: "'",
    nbsp: " ",
    ndash: "\u2013",
    mdash: "\u2014",
    rsquo: "\u2019",
    lsquo: "\u2018",
    rdquo: "\u201d",
    ldquo: "\u201c",
    bull: "\u2022",
  };
  return str.replace(/&(#x?[0-9a-fA-F]+|[a-zA-Z]+);/g, (full, entity) => {
    if (entity[0] === "#") {
      const code = entity[1] === "x" || entity[1] === "X"
        ? parseInt(entity.slice(2), 16)
        : parseInt(entity.slice(1), 10);
      return Number.isFinite(code) ? String.fromCodePoint(code) : full;
    }
    return Object.prototype.hasOwnProperty.call(named, entity) ? named[entity] : full;
  });
}

function cleanDescription(row, maxLen = 1400) {
  let raw = "";
  for (const k of ["description", "jobDescription", "descriptionText", "job_description", "snippet", "summary"]) {
    const val = row[k];
    if (typeof val === "string" && val.trim()) {
      raw = val;
      break;
    }
  }
  if (!raw) return "";
  let s = raw.replace(/<\s*br\s*\/?\s*>/gi, "\n");
  s = s.replace(/<\/\s*(p|div|li|h[1-6]|tr)\s*>/gi, "\n");
  s = s.replace(/<\s*li[^>]*>/gi, "\n- ");
  s = s.replace(/<[^>]+>/g, " ");
  s = decodeHtmlEntities(s);
  const lines = s.split("\n").map((ln) => ln.replace(/[ \t\r\f\v]+/g, " ").trim()).filter(Boolean);
  let out = lines.join("\n").replace(/\n{3,}/g, "\n\n").trim();
  if (out.length > maxLen) {
    const cut = out.lastIndexOf(" ", maxLen);
    out = (cut > Math.floor(maxLen / 2) ? out.slice(0, cut) : out.slice(0, maxLen)).replace(/[ ,.;:-]+$/, "") + "...";
  }
  return out;
}

function asList(value) {
  if (Array.isArray(value)) {
    const out = [];
    for (const v of value) {
      const item = v && typeof v === "object" ? (v.skill || v.name || "") : v;
      const c = clean(item);
      if (c) out.push(c);
    }
    return out;
  }
  if (typeof value === "string" && value.trim()) {
    return value.split(/[,;]/).map(clean).filter(Boolean);
  }
  return [];
}

function salaryText(row) {
  const text = clean(row.salaryText);
  if (text) return text;
  const lo = row.salaryMin;
  const hi = row.salaryMax;
  const cur = clean(row.salaryCurrency) || "USD";
  const period = clean(row.salaryPeriod).toLowerCase();
  const suffix = period ? ` / ${period}` : "";
  if (lo && hi) return `${cur} ${Number(lo).toLocaleString("en-US")}-${Number(hi).toLocaleString("en-US")}${suffix}`;
  if (lo || hi) return `${cur} ${Number(lo || hi).toLocaleString("en-US")}${suffix}`;
  if (row.fixedBudget) return `Fixed USD ${Number(row.fixedBudget).toLocaleString("en-US")}`;
  return "";
}

function locationText(row, fallback = "") {
  const parts = ["city", "state", "country"].map((k) => clean(row[k])).filter(Boolean);
  const deduped = [];
  for (const p of parts) {
    if (!deduped.some((d) => d.toLowerCase() === p.toLowerCase())) {
      deduped.push(p);
    }
  }
  return deduped.join(", ") || clean(row.location) || fallback;
}

const COMPANY_SUFFIX_RE = /\b(inc|incorporated|llc|ltd|limited|corp|corporation|co|company|technologies|technology|tech|labs|lab|group|pte)\b\.?/gi;

function normCompany(name) {
  if (!name) return "";
  return String(name).toLowerCase().replace(COMPANY_SUFFIX_RE, "").replace(/[^a-z0-9]+/g, "").trim();
}

function normTitle(title) {
  if (!title) return "";
  return String(title).toLowerCase().replace(/[^a-z0-9]+/g, " ").replace(/\s+/g, " ").trim();
}

const ID_LOC_RE = /\b(indonesia|jakarta|bandung|surabaya|bali|yogyakarta|jogja|semarang|medan|tangerang|bekasi|depok|bogor)\b/i;
const APAC_LOC_RE = /\b(apac|asia|southeast asia|singapore|malaysia|philippines|vietnam|thailand|australia|utc\+[6789]|gmt\+[6789]|wib|wita|wit)\b/i;
const WW_LOC_RE = /\b(worldwide|global|anywhere|work from anywhere|distributed|everywhere|international)\b/i;
const RESTRICTED_REGION_RE = /\b(united states|usa|u\.s\.|canada|germany|deutschland|uk|united kingdom|france|spain|netherlands|poland|italy|sweden|ireland|switzerland|europe|emea|north america|latam|mexico|colombia|brazil)\b|,\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\b/i;
const HYBRID_ONLY_RE = /\b(hybrid|in-office|on-site|onsite)\b/i;

function classifyIdEligibility(job) {
  const loc = clean(job.location);
  const src = clean(job.source).toLowerCase();
  if (ID_LOC_RE.test(loc)) return "indonesia";
  if (src === "upwork") return "worldwide";
  if ((WW_LOC_RE.test(loc) || loc.toLowerCase() === "remote") && !RESTRICTED_REGION_RE.test(loc)) return "worldwide";
  if (APAC_LOC_RE.test(loc) && !HYBRID_ONLY_RE.test(loc)) return "apac";
  return "";
}

const CATEGORY_RULES = [
  ["ai-engineer", ["ai ", " ai", "machine learning", "ml ", "llm", "genai", "deep learning", "nlp", "research scientist", "applied scientist"]],
  ["data-analyst", ["data analyst", "analytics", "business intelligence", "data scientist", "data engineer", "bi "]],
  ["product-manager", ["product manager", "product owner", "product lead", "product management"]],
  ["product-designer", ["product designer", "product design", "ux designer", "ui designer", "ui/ux", "ux/ui", "user experience", "user interface", "interaction designer", "design engineer"]],
  ["designer", ["designer", "brand design", "graphic design", "illustrator", "visual designer"]],
  ["customer-support", ["support", "customer success", "helpdesk", "technical account", "client service"]],
  ["virtual-assistant", ["virtual assistant", "executive assistant", "admin assistant", "operations coordinator"]],
  ["content-writer", ["writer", "copywriter", "editor", "content ", "technical writing", "documentation"]],
  ["digital-marketing", ["marketing", "seo", "growth", "paid social", "demand gen", "social media", "communications"]],
  ["video-editor", ["video", "motion", "multimedia", "animator"]],
  ["web-developer", [
    "developer", "engineer", "frontend", "front-end", "backend", "back-end",
    "full stack", "fullstack", "software", "devops", "sre", "site reliability",
    "qa ", "quality assurance", "security", "platform", "infrastructure", "web ",
    "react", "node", "typescript", "javascript", "python", "ruby", "golang",
    "java", "ios", "android", "mobile", "cloud", "architect", "systems",
  ]],
];

function inferCategory(title, extra = "") {
  const hay = `${title} ${extra}`.toLowerCase();
  for (const [cat, kws] of CATEGORY_RULES) {
    if (kws.some((kw) => hay.includes(kw))) return cat;
  }
  return "";
}

function makeId(source, url, title, company) {
  const basis = url || `${title}|${company}`;
  const hash = crypto.createHash("sha1").update(basis).digest("hex").slice(0, 12);
  return `${source}-${hash}`;
}

function formatEmploymentType(raw) {
  let emp = Array.isArray(raw) ? asList(raw).join(", ") : clean(raw);
  if (!emp) return "";
  if (emp === emp.toLowerCase() || emp.includes("_")) {
    emp = emp
      .toLowerCase()
      .replace(/_/g, "-")
      .replace(/\b\w/g, (ch) => ch.toUpperCase())
      .replace(/Full-Time/g, "Full-time")
      .replace(/Part-Time/g, "Part-time");
  }
  return emp;
}

function extractRows(body) {
  if (Array.isArray(body)) {
    return body.filter((r) => r && typeof r === "object" && !Array.isArray(r));
  }
  if (!body || typeof body !== "object") return [];
  for (const key of ["rows", "results", "data", "records", "items", "jobs", "output"]) {
    const val = body[key];
    if (Array.isArray(val) && val.length && val[0] && typeof val[0] === "object") {
      return val;
    }
    if (val && typeof val === "object" && !Array.isArray(val)) {
      const nested = extractRows(val);
      if (nested.length) return nested;
    }
  }
  let best = [];
  function walk(node, depth) {
    if (depth > 4 || !node) return;
    if (Array.isArray(node)) {
      const dicts = node.filter((r) => r && typeof r === "object" && !Array.isArray(r));
      if (dicts.length > best.length && dicts.some((r) => "jobTitle" in r || "title" in r)) {
        best = dicts;
      }
      for (const item of node.slice(0, 5)) walk(item, depth + 1);
    } else if (typeof node === "object") {
      for (const val of Object.values(node)) walk(val, depth + 1);
    }
  }
  walk(body, 0);
  return best;
}

function normalizeIndeedRow(row, keyword) {
  const title = clean(row.jobTitle || row.title);
  if (!title) return null;
  const company = clean(row.companyName || row.company);
  const url = clean(row.applyUrl || row.jobUrl || row.url);
  const employment = formatEmploymentType(row.employmentType);
  const job = {
    id: makeId("indeed", url, title, company),
    title,
    company,
    source: "indeed",
    location: locationText(row, "Remote, United States"),
    remote_type: clean(row.workplaceType).toLowerCase() || "remote",
    salary_text: salaryText(row),
    employment_type: employment,
    posted: clean(row.posted || row.postedDate || row.datePosted),
    url,
    skills: asList(row.skills).slice(0, 8),
    description: cleanDescription(row),
    category: inferCategory(title, `${employment} ${keyword}`),
  };
  job.id_eligibility = classifyIdEligibility(job);
  return job;
}

function dedupeJobs(jobs) {
  const seenUrl = new Set();
  const seenTc = new Set();
  const out = [];
  for (const job of jobs) {
    const ukey = job.url ? job.url.split("?")[0].toLowerCase() : "";
    if (ukey) {
      if (seenUrl.has(ukey)) continue;
      seenUrl.add(ukey);
    }
    const nt = normTitle(job.title);
    const nc = normCompany(job.company);
    const tckey = nc ? `tc|${nt}|${nc}` : `ts|${nt}|${job.source}`;
    if (seenTc.has(tckey)) continue;
    seenTc.add(tckey);
    out.push(job);
  }
  return out;
}

async function fetchMindcaseIndeed(keyword, apiKey) {
  const headers = {
    Authorization: `Bearer ${apiKey}`,
    Accept: "application/json",
    "User-Agent": "radar-loker-remote/1.0",
  };
  const runUrl = `${API_BASE}/v1/data/indeed/jobs/run?wait=true`;
  const resp = await fetch(runUrl, {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({
      params: {
        keyword,
        country: "US",
        remote: "remote",
        sort: "date",
        maxItems: 15,
      },
    }),
    signal: AbortSignal.timeout(API_TIMEOUT_MS),
  });
  if (!resp.ok) {
    const err = new Error(`Upstream HTTP ${resp.status}`);
    err.statusCode = 502;
    throw err;
  }
  let body = await resp.json();
  const deadline = Date.now() + API_TIMEOUT_MS;
  while (
    body &&
    typeof body === "object" &&
    (body.status === "queued" || body.status === "running") &&
    body.job_id
  ) {
    if (Date.now() >= deadline) {
      const err = new Error("Upstream search timed out");
      err.statusCode = 504;
      throw err;
    }
    await new Promise((r) => setTimeout(r, 2000));
    const pollResp = await fetch(`${API_BASE}/v1/jobs/${encodeURIComponent(body.job_id)}/results`, {
      method: "GET",
      headers,
      signal: AbortSignal.timeout(15000),
    });
    if (!pollResp.ok) {
      const err = new Error(`Upstream poll HTTP ${pollResp.status}`);
      err.statusCode = 502;
      throw err;
    }
    body = await pollResp.json();
  }
  if (body && typeof body === "object" && ["failed", "cancelled", "rejected_balance"].includes(body.status)) {
    const err = new Error(`Upstream job ${body.status}`);
    err.statusCode = 502;
    throw err;
  }
  return extractRows(body);
}

function sendJson(res, status, payload) {
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.end(JSON.stringify(payload));
}

module.exports = async function handler(req, res) {
  if (req.method === "OPTIONS") {
    res.statusCode = 204;
    res.end();
    return;
  }
  if (req.method !== "GET") {
    sendJson(res, 405, { error: "Method not allowed" });
    return;
  }

  const apiKey = (process.env.MINDCASE_API_KEY || "").trim();
  if (!apiKey) {
    sendJson(res, 503, { error: "Live search is currently unavailable (MINDCASE_API_KEY not configured)." });
    return;
  }

  const nowMs = Date.now();
  const ip = getClientIp(req);
  const rate = checkIpRateLimit(ip, nowMs);
  if (!rate.allowed) {
    res.setHeader("Retry-After", String(rate.retryAfterSec));
    sendJson(res, 429, { error: "Too many live search requests. Please wait a minute and try again." });
    return;
  }

  let rawKeyword = req.query && (req.query.keyword ?? req.query.q);
  if (rawKeyword === undefined) {
    try {
      const u = new URL(req.url || "/", "http://localhost");
      rawKeyword = u.searchParams.get("keyword") ?? u.searchParams.get("q") ?? "";
    } catch (_) {
      rawKeyword = "";
    }
  }
  const keyword = clean(rawKeyword);
  if (keyword.length < 2 || keyword.length > 80) {
    sendJson(res, 400, { error: "Keyword must be between 2 and 80 characters." });
    return;
  }

  const cacheKey = keyword.toLowerCase();
  const cachedPayload = getCachedKeyword(cacheKey, nowMs);
  if (cachedPayload) {
    res.setHeader("Cache-Control", "public, s-maxage=3600, stale-while-revalidate=300");
    sendJson(res, 200, { ...cachedPayload, cached: true });
    return;
  }

  const today = utcDateKey(nowMs);
  if (dailyDate !== today) {
    dailyDate = today;
    dailyCalls = 0;
  }
  if (dailyCalls >= DAILY_LIMIT) {
    sendJson(res, 429, { error: "Daily live search limit reached (200 calls/day). Please try again tomorrow." });
    return;
  }
  dailyCalls += 1;

  try {
    const rows = await fetchMindcaseIndeed(keyword, apiKey);
    const nowIso = new Date(nowMs).toISOString();
    const normalized = rows
      .map((r) => normalizeIndeedRow(r, keyword))
      .filter(Boolean)
      .map((j) => ({ ...j, live_source: true, saved_at: nowIso }));
    const jobs = dedupeJobs(normalized);
    let persisted = false;
    try {
      const saveRes = await saveLiveJobs(jobs, nowMs);
      persisted = Boolean(saveRes && saveRes.persisted);
    } catch (_) {}
    const payload = {
      keyword,
      source: "indeed",
      cached: false,
      persisted,
      fetched_at: nowIso,
      count: jobs.length,
      jobs,
    };
    setCachedKeyword(cacheKey, payload, nowMs);
    res.setHeader("Cache-Control", "public, s-maxage=3600, stale-while-revalidate=300");
    sendJson(res, 200, payload);
  } catch (err) {
    const status = err && err.statusCode ? err.statusCode : 502;
    sendJson(res, status, { error: "Live search failed. Please try again later." });
  }
};
