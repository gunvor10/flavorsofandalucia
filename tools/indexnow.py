#!/usr/bin/env python3
"""Tell Bing (and so ChatGPT/Copilot), Yandex, Seznam, Naver… about new or changed pages via IndexNow.

Run AFTER the push is live (the key file <key>.txt must be reachable on the site).
  python3 tools/indexnow.py          # pages changed in the last commit (index.html, sitemap, llms.txt)
  python3 tools/indexnow.py --all    # every URL in sitemap.xml (use rarely, e.g. after a big restructure)
The key is the 32-hex .txt file in the site root (keep it; the Design export does not contain it).
"""
import glob, json, os, re, subprocess, sys, urllib.request

HOST = "flavorsofandalucia.com"
root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
keys = [os.path.basename(p)[:-4] for p in glob.glob(os.path.join(root, "*.txt")) if re.fullmatch(r"[0-9a-f]{32}", os.path.basename(p)[:-4])]
if len(keys) != 1:
    sys.exit("IndexNow key file (32 hex chars .txt in site root) not found")
key = keys[0]

sitemap = open(os.path.join(root, "sitemap.xml")).read()
all_urls = re.findall(r"<loc>(.*?)</loc>", sitemap)
if "--all" in sys.argv:
    urls = all_urls
else:
    changed = subprocess.run(["git", "-C", root, "diff", "--name-only", "HEAD~1", "HEAD"], capture_output=True, text=True).stdout.split()
    urls = []
    for f in changed:
        if f.endswith("index.html"):
            path = "/" + f[: -len("index.html")]
            u = f"https://{HOST}{path}"
            if u in all_urls:
                urls.append(u)
    if not urls:
        sys.exit("No changed pages in the last commit — nothing to send (use --all to send everything).")

body = json.dumps({"host": HOST, "key": key, "keyLocation": f"https://{HOST}/{key}.txt", "urlList": urls}).encode()
req = urllib.request.Request("https://api.indexnow.org/indexnow", data=body, headers={"Content-Type": "application/json; charset=utf-8"})
try:
    with urllib.request.urlopen(req, timeout=30) as r:
        print(f"IndexNow: {r.status} — {len(urls)} URLs sent")
except urllib.error.HTTPError as e:
    sys.exit(f"IndexNow error {e.code}: {e.read().decode()[:300]}")
