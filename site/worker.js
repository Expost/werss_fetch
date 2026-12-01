// Cloudflare Worker + KV: public feed site + token-protected upload.
// Routes:
//   GET /                         -> HTML index
//   GET /feeds.json               -> manifest
//   GET /feed/<slug>.xml          -> RSS
//   POST /api/feeds/<slug>?name=  -> upload (Bearer)
const MAX_BODY = 5 * 1024 * 1024;
const SLUG = /^[a-z0-9][a-z0-9_-]{0,31}$/;

const json = (obj, status = 200) => new Response(JSON.stringify(obj), {
  status,
  headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
});

function same(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

function esc(s) {
  return String(s || "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function fmtCst(iso) {
  const d = new Date(iso);
  if (!iso || Number.isNaN(d.getTime())) return iso || "";
  const cst = new Date(d.getTime() + 8 * 3600 * 1000);
  return cst.toISOString().slice(0, 16).replace("T", " ") + " +08";
}

function feedName(xml, fallback) {
  const m = xml.match(/<channel[^>]*>[\s\S]*?<title[^>]*>([\s\S]*?)<\/title>/i);
  return (m ? m[1].replace(/<[^>]+>/g, "").trim() : fallback).slice(0, 80) || fallback;
}

async function manifest(env) {
  return JSON.parse((await env.FEEDS.get("manifest")) || "[]");
}

async function index(env) {
  const list = await manifest(env);
  const rows = list.map(f => `<li><a href="/feed/${encodeURIComponent(f.slug)}.xml">${esc(f.name)}</a>
    <span>${esc(fmtCst(f.updated))} · ${Math.round((f.bytes || 0) / 1024)} KB</span></li>`).join("");
  return new Response(`<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>公众号 RSS</title>
<style>body{font:16px/1.6 system-ui,sans-serif;max-width:760px;margin:40px auto;padding:0 16px;background:#111;color:#eee}
a{color:#8ec5ff}li{margin:10px 0;display:flex;justify-content:space-between;gap:12px;border-bottom:1px solid #333;padding-bottom:8px}
span{color:#888;font-size:13px;white-space:nowrap}</style>
<h1>公众号 RSS</h1><ul>${rows || "<li>还没有源</li>"}</ul></html>`, {
    headers: { "content-type": "text/html; charset=utf-8", "cache-control": "public, max-age=60" },
  });
}

async function upload(req, env, url) {
  const expected = "Bearer " + (env.UPLOAD_TOKEN || "");
  const got = req.headers.get("authorization") || "";
  if (!env.UPLOAD_TOKEN || !same(got, expected)) return new Response("unauthorized", { status: 401 });

  const slug = decodeURIComponent(url.pathname.slice("/api/feeds/".length)).replace(/\.xml$/i, "");
  if (!SLUG.test(slug)) return json({ error: "bad slug" }, 400);

  const len = Number(req.headers.get("content-length") || 0);
  if (len > MAX_BODY) return json({ error: "too large" }, 413);
  const buf = await req.arrayBuffer();
  if (buf.byteLength > MAX_BODY) return json({ error: "too large" }, 413);
  const xml = new TextDecoder().decode(buf);
  const head = xml.trimStart().slice(0, 200).toLowerCase();
  if (!head.startsWith("<?xml") && !head.startsWith("<rss")) return json({ error: "not xml" }, 400);
  if (/<!doctype|<!entity/i.test(xml)) return json({ error: "doctype forbidden" }, 400);
  if (!/<rss[\s>]/i.test(xml) || !/<channel[\s>]/i.test(xml)) return json({ error: "not rss" }, 400);

  const prev = await env.FEEDS.get("feed:" + slug);
  if (prev === xml) return json({ ok: true, unchanged: true });
  const name = (url.searchParams.get("name") || feedName(xml, slug)).slice(0, 80);
  const now = new Date().toISOString();
  await env.FEEDS.put("feed:" + slug, xml);
  const list = (await manifest(env)).filter(f => f.slug !== slug);
  list.unshift({ slug, name, updated: now, bytes: buf.byteLength });
  await env.FEEDS.put("manifest", JSON.stringify(list.slice(0, 200)));
  return json({ ok: true, slug, bytes: buf.byteLength });
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (req.method === "GET" && url.pathname === "/") return index(env);
    if (req.method === "GET" && url.pathname === "/feeds.json") return json(await manifest(env));
    if (req.method === "GET" && url.pathname.startsWith("/feed/") && url.pathname.endsWith(".xml")) {
      const slug = decodeURIComponent(url.pathname.slice(6, -4));
      if (!SLUG.test(slug)) return new Response("not found", { status: 404 });
      const body = await env.FEEDS.get("feed:" + slug);
      if (!body) return new Response("not found", { status: 404 });
      return new Response(body, { headers: {
        "content-type": "application/rss+xml; charset=utf-8",
        "cache-control": "public, max-age=60",
        "x-content-type-options": "nosniff",
      }});
    }
    if (req.method === "POST" && url.pathname.startsWith("/api/feeds/")) return upload(req, env, url);
    return new Response("not found", { status: 404 });
  },
};
