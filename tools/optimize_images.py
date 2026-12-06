#!/usr/bin/env python3
"""Make photos load fast on flavorsofandalucia.com (run after the other tools, before prerender + seo_check).

For every image the pages load from uploads/ (JPG/JPEG/PNG over 40 KB, logos with transparency too):
  - writes a WebP copy next to it: max 1600 px on the long side (quality 76), plus smaller copies
    <name>-480.webp and <name>-960.webp for phones;
  - points every RELATIVE page link (src="uploads/…", img: "../uploads/…") at the .webp, and gives
    each <img> a srcset with the three sizes, so a phone downloads the small one;
  - favicon / apple-touch-icon PNGs get a 180 px PNG copy (<name>-180.png) instead (icons stay PNG).
The original file stays in uploads/ untouched, so absolute links (og:image, schema, Google Images,
old blog links) keep working. A WebP is only used if it is at least 15 % smaller.

tools/optimized_images.json remembers each original's hash → its copies, so on the next Design
export the photos are not converted again (only the links are rewritten) and git sees no churn.

Usage:  python3 tools/optimize_images.py [site_dir]
Needs Pillow with WebP (python3 -m pip install pillow).
"""
import hashlib
import json
import os
import re
import sys
import urllib.parse

from PIL import Image, ImageOps

MAX_PX = 1600
SMALL = (480, 960)
QUALITY = 76
MIN_BYTES = 40_000
MIN_SAVING = 0.15
SIZES = "100vw"

root = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), ".."))
uploads = os.path.join(root, "uploads")
memo_path = os.path.join(root, "tools", "optimized_images.json")
memo = json.load(open(memo_path)) if os.path.exists(memo_path) else {}

REF = re.compile(r'(?<![\w/.:-])((?:\.\./)*uploads/)([^"\'\s)<>?#]+?\.(?:jpe?g|png))(?=["\'\s)<>?#])', re.I)
IMG = re.compile(r"<img\b[^>]*>", re.I)
LINK = re.compile(r"<link\b[^>]*>", re.I)


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def safe_base(name):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.splitext(name)[0]).strip("-")


def save_webp(im, dst, width=None):
    im = im.copy()
    if width:
        im.thumbnail((width, 10_000), Image.LANCZOS)
    im.save(dst, "WEBP", quality=QUALITY, method=6)
    return im.size[0]


def webp_for(name):
    """name = file inside uploads/ (decoded). Returns memo entry {'webp', 'w': {width: file}} or None."""
    src = os.path.join(uploads, name)
    if not os.path.isfile(src):
        return None
    h = sha(src)
    m = memo.get(name)
    if m and m.get("sha") == h and m.get("v") == 2:
        files = [m["webp"], *m.get("w", {}).values()] if m.get("webp") else []
        if all(os.path.exists(os.path.join(uploads, f)) for f in files):
            return m if m.get("webp") else None
    size = os.path.getsize(src)
    if size < MIN_BYTES:
        memo[name] = {"sha": h, "webp": None, "v": 2}
        return None
    im = ImageOps.exif_transpose(Image.open(src))
    alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
    im = im.convert("RGBA" if alpha else "RGB")
    im.thumbnail((MAX_PX, MAX_PX), Image.LANCZOS)
    base = safe_base(name)
    # keep the name of an earlier run, else <base>.webp (or <base>-<n>.webp if another original took it)
    out = (m or {}).get("webp") or base + ".webp"
    taken = {v.get("webp") for k, v in memo.items() if k != name}
    n = 1
    while out in taken:
        out, n = f"{base}-{n}.webp", n + 1
    dst = os.path.join(uploads, out)
    full_w = save_webp(im, dst)
    if os.path.getsize(dst) > size * (1 - MIN_SAVING):
        os.remove(dst)
        memo[name] = {"sha": h, "webp": None, "v": 2}
        return None
    widths = {}
    stem = out[:-5]
    for w in SMALL:
        if full_w > w * 1.2:
            f = f"{stem}-{w}.webp"
            save_webp(im, os.path.join(uploads, f), w)
            if os.path.getsize(os.path.join(uploads, f)) < os.path.getsize(dst):
                widths[str(w)] = f
            else:
                os.remove(os.path.join(uploads, f))
    widths[str(full_w)] = out
    memo[name] = {"sha": h, "webp": out, "w": widths, "v": 2}
    print(f"  {name}: {size // 1000} KB -> {out} {os.path.getsize(dst) // 1000} KB (+{len(widths) - 1} smaller)")
    return memo[name]


def icon_for(name):
    """Small PNG copy (180 px) for favicon / apple-touch-icon links."""
    src = os.path.join(uploads, name)
    if name.endswith("-180.png") or not os.path.isfile(src) or os.path.getsize(src) < MIN_BYTES:
        return None
    out = safe_base(name) + "-180.png"
    dst = os.path.join(uploads, out)
    h = sha(src)
    key = "icon:" + name
    if memo.get(key, {}).get("sha") != h or not os.path.exists(dst):
        im = Image.open(src).convert("RGBA")
        im.thumbnail((180, 180), Image.LANCZOS)
        im.quantize(256, method=Image.Quantize.FASTOCTREE).save(dst, "PNG", optimize=True)
        memo[key] = {"sha": h, "png": out}
    return out


links = 0
changed_files = 0
webp_names = {}  # webp file -> memo entry, for the srcset pass

for d, dirs, files in os.walk(root):
    dirs[:] = [x for x in dirs if not x.startswith(".") and x not in ("tools", "uploads", "node_modules")]
    for f in files:
        if not f.endswith((".html", ".js", ".css")):
            continue
        p = os.path.join(d, f)
        s = open(p, encoding="utf-8").read()
        orig = s

        # 1. icons in <link> tags → small PNG (and leave them out of the WebP pass)
        def link_sub(m):
            tag = m.group(0)
            if not re.search(r'rel="(?:icon|shortcut icon|apple-touch-icon)"', tag):
                return tag
            def r(mm):
                small = icon_for(urllib.parse.unquote(mm.group(2)))
                return mm.group(1) + urllib.parse.quote(small) if small else mm.group(0)
            return REF.sub(r, tag).replace("uploads/", "uploads\x00/")  # protect from pass 2

        s = LINK.sub(link_sub, s)

        # 2. every other relative image link → WebP
        def sub(m):
            global links
            e = webp_for(urllib.parse.unquote(m.group(2)))
            if not e:
                return m.group(0)
            links += 1
            webp_names[e["webp"]] = e
            return m.group(1) + urllib.parse.quote(e["webp"])

        s = REF.sub(sub, s).replace("uploads\x00/", "uploads/")

        # 3. <img src="…/uploads/X.webp"> without srcset → add the three sizes
        def img_sub(m):
            tag = m.group(0)
            if "srcset" in tag.lower():
                return tag
            sm = re.search(r'\ssrc="((?:\.\./)*uploads/)([^"{}]+\.webp)"', tag)
            if not sm:
                return tag
            e = webp_names.get(urllib.parse.unquote(sm.group(2))) or next(
                (v for v in memo.values() if v.get("webp") == urllib.parse.unquote(sm.group(2))), None)
            if not e or len(e.get("w", {})) < 2:
                return tag
            pre = sm.group(1)
            srcset = ", ".join(f"{pre}{urllib.parse.quote(fn)} {w}w"
                               for w, fn in sorted(e["w"].items(), key=lambda x: int(x[0])))
            return tag[:sm.end()] + f' srcset="{srcset}" sizes="{SIZES}"' + tag[sm.end():]

        if f.endswith(".html"):
            s = IMG.sub(img_sub, s)

        if s != orig:
            open(p, "w", encoding="utf-8").write(s)
            changed_files += 1

json.dump(memo, open(memo_path, "w"), indent=1, sort_keys=True, ensure_ascii=False)
print(f"optimize_images: {links} image links in {changed_files} files use WebP (+ phone sizes)")
