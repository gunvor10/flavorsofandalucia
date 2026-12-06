#!/usr/bin/env python3
"""Make photos load fast on flavorsofandalucia.com (run LAST, after the other tools, before seo_check.py).

For every photo the pages load from uploads/ (JPG/JPEG, or PNG without transparency) over 120 KB:
  - writes a WebP copy next to it: max 1600 px on the long side, quality 76;
  - points every RELATIVE page link (src="uploads/…", img: "../uploads/…") at the .webp.
The original file stays in uploads/ untouched, so absolute links (og:image, schema, Google Images,
old blog links) keep working. A WebP is only used if it is at least 15 % smaller.

tools/optimized_images.json remembers each original's hash → its WebP, so on the next Design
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
QUALITY = 76
MIN_BYTES = 120_000
MIN_SAVING = 0.15

root = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), ".."))
uploads = os.path.join(root, "uploads")
memo_path = os.path.join(root, "tools", "optimized_images.json")
memo = json.load(open(memo_path)) if os.path.exists(memo_path) else {}

REF = re.compile(r'(?<![\w/.:-])((?:\.\./)*uploads/)([^"\'\s)<>?#]+?\.(?:jpe?g|png))(?=["\'\s)<>?#])', re.I)


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def webp_for(name):
    """name = file name inside uploads/ (decoded). Returns the webp file name, or None to keep the original."""
    src = os.path.join(uploads, name)
    if not os.path.isfile(src):
        return None
    h = sha(src)
    m = memo.get(name)
    if m and m.get("sha") == h:
        if m.get("webp") and os.path.exists(os.path.join(uploads, m["webp"])):
            return m["webp"]
        if m.get("webp") is None:
            return None
    size = os.path.getsize(src)
    if size < MIN_BYTES:
        memo[name] = {"sha": h, "webp": None}
        return None
    im = Image.open(src)
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        memo[name] = {"sha": h, "webp": None}  # logos / transparent PNGs stay as they are
        return None
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((MAX_PX, MAX_PX), Image.LANCZOS)
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.splitext(name)[0]).strip("-")
    out = base + ".webp"
    taken = {v.get("webp") for k, v in memo.items() if k != name}
    n = 1
    while out in taken or (os.path.exists(os.path.join(uploads, out)) and (m or {}).get("webp") != out
                           and not any(v.get("webp") == out for v in memo.values())):
        out = f"{base}-{n}.webp"
        n += 1
    dst = os.path.join(uploads, out)
    im.save(dst, "WEBP", quality=QUALITY, method=6)
    if os.path.getsize(dst) > size * (1 - MIN_SAVING):
        os.remove(dst)
        memo[name] = {"sha": h, "webp": None}
        return None
    memo[name] = {"sha": h, "webp": out}
    print(f"  {name}: {size // 1000} KB -> {out} {os.path.getsize(dst) // 1000} KB")
    return out


changed_files = 0
links = 0
for d, dirs, files in os.walk(root):
    dirs[:] = [x for x in dirs if not x.startswith(".") and x not in ("tools", "uploads", "node_modules")]
    for f in files:
        if not f.endswith((".html", ".js", ".css")):
            continue
        p = os.path.join(d, f)
        s = open(p, encoding="utf-8").read()

        def sub(m):
            global links
            name = urllib.parse.unquote(m.group(2))
            w = webp_for(name)
            if not w:
                return m.group(0)
            links += 1
            return m.group(1) + urllib.parse.quote(w)

        new = REF.sub(sub, s)
        if new != s:
            open(p, "w", encoding="utf-8").write(new)
            changed_files += 1

json.dump(memo, open(memo_path, "w"), indent=1, sort_keys=True, ensure_ascii=False)
before = sum(os.path.getsize(os.path.join(uploads, k)) for k, v in memo.items()
             if v.get("webp") and os.path.exists(os.path.join(uploads, k)))
after = sum(os.path.getsize(os.path.join(uploads, v["webp"])) for v in memo.values() if v.get("webp"))
print(f"optimize_images: {links} links in {changed_files} files now use WebP "
      f"({before / 1e6:.1f} MB of photos -> {after / 1e6:.1f} MB)")
