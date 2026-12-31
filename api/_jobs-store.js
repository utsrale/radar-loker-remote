"use strict";

const fs = require("fs");
const path = require("path");

const MAX_AGE_DAYS = 45;
const MAX_AGE_MS = MAX_AGE_DAYS * 86400 * 1000;
const LIVE_BLOB_PATH = "live-jobs.json";
const BLOB_API = "https://blob.vercel-storage.com";

let memoryLiveJobs = [];

function normalizeUrlKey(url) {
  if (!url) return "";
  return String(url).split("?")[0].replace(/\/+$/, "").toLowerCase();
}

function parsePostedMs(raw, fallbackMs = 0) {
  if (!raw) return fallbackMs;
  const s = String(raw).trim();
  if (!s) return fallbackMs;
  const parsed = Date.parse(s);
  if (!Number.isNaN(parsed)) return parsed;
  const low = s.toLowerCase();
  const now = Date.now();
  if (low === "today" || low === "just now" || low === "baru") return now;
  if (low === "yesterday" || low === "kemarin") return now - 86400 * 1000;
  const m = low.match(/(\d+)\s*(min|hour|jam|day|hari|week|minggu|month|bulan)/i);
  if (!m) return fallbackMs;
  const n = parseInt(m[1], 10);
  const u = m[2].toLowerCase();
  const mult = /min/.test(u)
    ? 60 * 1000
    : /hour|jam/.test(u)
      ? 3600 * 1000
      : /day|hari/.test(u)
        ? 86400 * 1000
        : /week|minggu/.test(u)
          ? 7 * 86400 * 1000
          : 30 * 86400 * 1000;
  return now - n * mult;
}

function isFreshWithinDays(job, nowMs, maxDays = MAX_AGE_DAYS) {
  const fallback = parsePostedMs(job && job.saved_at, nowMs);
  const ts = parsePostedMs(job && job.posted, fallback);
  return (nowMs - ts) <= maxDays * 86400 * 1000;
}

function mergeAndDedupeJobs(baseJobs, extraJobs, nowMs = Date.now()) {
  const seenIds = new Set();
  const seenUrls = new Set();
  const merged = [];

  for (const job of [...(baseJobs || []), ...(extraJobs || [])]) {
    if (!job || !job.title) continue;
    if (!isFreshWithinDays(job, nowMs, MAX_AGE_DAYS)) continue;
    const id = job.id ? String(job.id) : "";
    const ukey = normalizeUrlKey(job.url);
    if (id && seenIds.has(id)) continue;
    if (ukey && seenUrls.has(ukey)) continue;
    if (id) seenIds.add(id);
    if (ukey) seenUrls.add(ukey);
    merged.push(job);
  }

  merged.sort((a, b) => {
    const tb = parsePostedMs(b.posted, parsePostedMs(b.saved_at, 0));
    const ta = parsePostedMs(a.posted, parsePostedMs(a.saved_at, 0));
    return tb - ta;
  });

  return merged;
}

function readStaticDataset() {
  const filePath = path.join(__dirname, "..", "data", "jobs.json");
  try {
    const raw = fs.readFileSync(filePath, "utf8");
    const data = JSON.parse(raw);
    return {
      meta: data && data.meta ? data.meta : {},
      jobs: Array.isArray(data && data.jobs) ? data.jobs : [],
    };
  } catch (_) {
    return { meta: {}, jobs: [] };
  }
}

async function readLiveJobs() {
  const token = (process.env.BLOB_READ_WRITE_TOKEN || "").trim();
  if (!token) {
    return memoryLiveJobs;
  }
  try {
    const listUrl = `${BLOB_API}?prefix=${encodeURIComponent(LIVE_BLOB_PATH)}&limit=5`;
    const listResp = await fetch(listUrl, {
      method: "GET",
      headers: {
        Authorization: `Bearer ${token}`,
        "x-api-version": "7",
      },
      signal: AbortSignal.timeout(8000),
    });
    if (!listResp.ok) return memoryLiveJobs;
    const listData = await listResp.json();
    const blobs = Array.isArray(listData && listData.blobs) ? listData.blobs : [];
    const target = blobs.find((b) => b && b.pathname === LIVE_BLOB_PATH);
    if (!target || !target.url) {
      return memoryLiveJobs;
    }
    const dataResp = await fetch(target.url, {
      method: "GET",
      signal: AbortSignal.timeout(8000),
    });
    if (!dataResp.ok) return memoryLiveJobs;
    const payload = await dataResp.json();
    if (Array.isArray(payload && payload.jobs)) {
      memoryLiveJobs = payload.jobs;
    }
    return memoryLiveJobs;
  } catch (_) {
    return memoryLiveJobs;
  }
}

async function saveLiveJobs(incomingJobs, nowMs = Date.now()) {
  const nowIso = new Date(nowMs).toISOString();
  const tagged = (incomingJobs || []).map((job) => ({
    ...job,
    live_source: true,
    saved_at: job.saved_at || nowIso,
  }));

  const existing = await readLiveJobs();
  const mergedLive = mergeAndDedupeJobs(tagged, existing, nowMs);
  memoryLiveJobs = mergedLive;

  const token = (process.env.BLOB_READ_WRITE_TOKEN || "").trim();
  let wroteToBlob = false;
  if (token) {
    try {
      const putUrl = `${BLOB_API}/${LIVE_BLOB_PATH}`;
      const putResp = await fetch(putUrl, {
        method: "PUT",
        headers: {
          Authorization: `Bearer ${token}`,
          "x-api-version": "7",
          "x-add-random-suffix": "0",
          "x-allow-overwrite": "1",
          "x-content-type": "application/json",
          "x-cache-control-max-age": "60",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          updated_at: nowIso,
          count: mergedLive.length,
          jobs: mergedLive,
        }),
        signal: AbortSignal.timeout(10000),
      });
      wroteToBlob = putResp.ok;
    } catch (_) {
      wroteToBlob = false;
    }
  }

  return { persisted: wroteToBlob, total_live: mergedLive.length };
}

async function getMergedDataset(nowMs = Date.now()) {
  const staticData = readStaticDataset();
  const liveJobs = await readLiveJobs();
  const jobs = mergeAndDedupeJobs(staticData.jobs, liveJobs, nowMs);

  const perSource = {};
  let liveCount = 0;
  for (const j of jobs) {
    const src = j.source || "other";
    perSource[src] = (perSource[src] || 0) + 1;
    if (j.live_source) liveCount += 1;
  }

  return {
    meta: {
      ...staticData.meta,
      total: jobs.length,
      live_count: liveCount,
      per_source: perSource,
      merged_at: new Date(nowMs).toISOString(),
    },
    jobs,
  };
}

module.exports = {
  MAX_AGE_DAYS,
  MAX_AGE_MS,
  normalizeUrlKey,
  parsePostedMs,
  isFreshWithinDays,
  mergeAndDedupeJobs,
  readStaticDataset,
  readLiveJobs,
  saveLiveJobs,
  getMergedDataset,
};
