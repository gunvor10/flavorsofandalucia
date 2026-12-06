// Pre-draw every page so it shows instantly (run after optimize_images.py, before seo_check.py).
//
// Design pages are templates (<x-dc>) that stay hidden until support.js has downloaded React and
// drawn them — on a slow phone that is several seconds of blank page (LCP 7–14 s). This tool opens
// each page in headless Chrome at phone width (390 px) and desktop width (1280 px), copies what React
// drew, and puts both copies into the HTML right before <x-dc>:
//   <div id="dc-pre-m"> (shown < 960 px)  and  <div id="dc-pre-d"> (shown ≥ 960 px)
// Visitors and crawlers see the page at once; when React has drawn the live page, a tiny script
// removes the copies. Nothing else changes, and the block is replaced on every run.
//
// Setup once:  cd tools/prerender && npm install
// Usage:       node tools/prerender/prerender.mjs [site_dir]
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(process.argv[2] || path.join(here, "..", ".."));
const CHROME = process.env.CHROME_PATH || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const START = "<!-- prerender:start (tools/prerender) -->";
const END = "<!-- prerender:end -->";
const WIDTHS = { m: 390, d: 1280 };
const fontsFile = path.join(here, "..", "fonts.css");
const FONTS_CSS = fs.existsSync(fontsFile) ? fs.readFileSync(fontsFile, "utf8").trim() : "";

const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
  ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".woff2": "font/woff2", ".ico": "image/x-icon" };

// Serve the site folder locally (pages are drawn from the files on disk, not the live site).
const server = http.createServer((req, res) => {
  let p = decodeURIComponent(new URL(req.url, "http://x").pathname);
  let f = path.join(root, p);
  if (!f.startsWith(root)) { res.writeHead(403).end(); return; }
  if (fs.existsSync(f) && fs.statSync(f).isDirectory()) f = path.join(f, "index.html");
  if (!fs.existsSync(f)) { res.writeHead(404).end(); return; }
  res.writeHead(200, { "content-type": TYPES[path.extname(f).toLowerCase()] || "application/octet-stream" });
  fs.createReadStream(f).pipe(res);
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const base = `http://127.0.0.1:${server.address().port}`;

function pages(dir, out = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    if (e.name.startsWith(".") || ["tools", "uploads", "node_modules"].includes(e.name)) continue;
    const p = path.join(dir, e.name);
    if (e.isDirectory()) pages(p, out);
    else if (e.name === "index.html") out.push(p);
  }
  return out;
}

const browser = await puppeteer.launch({ executablePath: CHROME, headless: true, args: ["--no-sandbox"] });
const tab = await browser.newPage();
await tab.setRequestInterception(true);
tab.on("request", (r) => {
  const u = r.url();
  // Only the site itself + React are needed to draw; skip photos, fonts, analytics, ads.
  const keep = u.startsWith(base) && !/\.(webp|jpe?g|png|gif|svg|woff2?)(\?|$)/i.test(u) || /unpkg\.com\/react/.test(u);
  keep ? r.continue() : r.abort();
});

function stripBlock(html) {
  const a = html.indexOf(START);
  if (a < 0) return html;
  const b = html.indexOf(END, a);
  return html.slice(0, a).replace(/\n$/, "") + html.slice(b + END.length);
}

async function draw(url, width) {
  await tab.setViewport({ width, height: 900, isMobile: width < 600, deviceScaleFactor: 1 });
  await tab.goto(url, { waitUntil: "networkidle0", timeout: 60000 });
  await tab.waitForFunction(() => document.querySelector("#dc-root")?.children.length > 0, { timeout: 30000 });
  await new Promise((r) => setTimeout(r, 400)); // let requestAnimationFrame layout fixes run
  return tab.evaluate(() => {
    const r = document.querySelector("#dc-root").cloneNode(true);
    r.querySelectorAll("script").forEach((s) => s.remove());
    r.querySelectorAll("[data-dc-tpl]").forEach((e) => e.removeAttribute("data-dc-tpl"));
    // hidden slides (opacity 0) must not download their photo in the copy
    r.querySelectorAll("[style*='background-image']").forEach((e) => {
      if (e.style.opacity === "0") e.style.backgroundImage = "none";
    });
    return r.innerHTML;
  });
}

let done = 0;
const failed = [];
for (const file of pages(root)) {
  const rel = path.relative(root, path.dirname(file)).split(path.sep).join("/");
  const src = stripBlock(fs.readFileSync(file, "utf8"));
  if (!src.includes("<x-dc>") || /http-equiv="refresh"/.test(src.slice(0, src.indexOf("</head>")))) {
    fs.writeFileSync(file, src);
    continue;
  }
  // Load the page WITHOUT any old copy, so we copy the live drawing only.
  fs.writeFileSync(file, src);
  try {
    const url = `${base}/${rel ? rel + "/" : ""}`;
    const snaps = {};
    for (const [k, w] of Object.entries(WIDTHS)) snaps[k] = await draw(url, w);
    // phone copy: background photos (hero slider) use the 960 px WebP if optimize_images.py made one
    snaps.m = snaps.m.replace(/url\((&quot;|["']?)((?:\.\.\/)*uploads\/)([^"'&)]+?)\.webp\1\)/g, (all, q, pre, name) =>
      fs.existsSync(path.join(root, "uploads", decodeURIComponent(name) + "-960.webp")) ? `url(${q}${pre}${name}-960.webp${q})` : all);
    const block = [
      START,
      "<style>x-dc{display:none!important}html,body{margin:0}#dc-pre-m>.sc-host,#dc-pre-d>.sc-host{min-height:100%}" +
        "@media(max-width:959px){#dc-pre-d{display:none}}@media(min-width:960px){#dc-pre-m{display:none}}</style>",
      `<div id="dc-pre-m">${snaps.m}</div>`,
      `<div id="dc-pre-d">${snaps.d}</div>`,
      "<script>(function(){var o=new MutationObserver(function(){var r=document.getElementById('dc-root');" +
        "if(r&&r.firstElementChild){['dc-pre-m','dc-pre-d'].forEach(function(i){var e=document.getElementById(i);if(e)e.remove();});o.disconnect();}});" +
        "o.observe(document.documentElement,{childList:true,subtree:true});})();</script>",
      END,
    ].join("\n");
    let out = src.replace("<x-dc>", block + "\n<x-dc>");
    // support.js (draws the live page): start it only after the copy has been painted, so the first
    // view never waits for React and Google measures the copy as the page's main content.
    out = out.replace(/<script src="((?:\.\.\/)*support\.js)"><\/script>/,
      "<script>document.addEventListener('DOMContentLoaded',function(){requestAnimationFrame(function(){setTimeout(function(){" +
      "var s=document.createElement('script');s.src='$1';document.head.appendChild(s);},0);});});</script>");
    // Fonts: Prata + Heebo served from our own /fonts/ (tools/fonts.css), the two main files preloaded.
    // Prata (headings) uses font-display:block so the first copy already shows the real heading font —
    // otherwise Google counts the heading again when the live page redraws it in the bigger real font.
    if (FONTS_CSS) {
      out = out.replace(/<link href="https:\/\/fonts\.googleapis\.com\/css2\?family=Prata(?:&amp;|&)family=Heebo[^"]*" rel="stylesheet">/,
        '<link rel="preload" as="font" type="font/woff2" href="/fonts/prata-latin.woff2" crossorigin>' +
        '<link rel="preload" as="font" type="font/woff2" href="/fonts/heebo-latin.woff2" crossorigin>' +
        `<style>${FONTS_CSS}</style>`);
    }
    fs.writeFileSync(file, out);
    done++;
  } catch (e) {
    failed.push(`/${rel}/ (${e.message.split("\n")[0]})`);
  }
}
await browser.close();
server.close();
console.log(`prerender: ${done} pages pre-drawn` + (failed.length ? `; FAILED: ${failed.join(", ")}` : ""));
process.exit(failed.length ? 1 : 0);
