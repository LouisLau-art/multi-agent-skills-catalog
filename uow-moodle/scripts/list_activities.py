#!/usr/bin/env python3
"""List the assign activities of a course, then optionally fetch one by title."""
import json, re, sys, time
from pathlib import Path
import requests
from bs4 import BeautifulSoup

BASE = "https://moodle.uowplatform.edu.au"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/161.0.0.0 Safari/537.36")

def sess():
    d = json.load(open("/home/louis/Downloads/UOW_Moodle/auth.json"))
    s = requests.Session(); s.headers.update({"User-Agent": UA})
    for c in d.get("cookies", d):
        if "uowplatform" in c["domain"] or "uow.edu.au" in c["domain"]:
            s.cookies.set(c["name"], c["value"], domain=c["domain"], path=c.get("path","/"))
    return s

def activities(s, cid):
    r = s.get(f"{BASE}/course/view.php?id={cid}", timeout=60)
    soup = BeautifulSoup(r.text, "html.parser")
    out, seen = [], set()
    for sec in soup.select("li.section"):
        h = sec.select_one(".sectionname, h3")
        sname = h.get_text(" ", strip=True) if h else ""
        for li in sec.select("li.activity"):
            a = li.select_one('a[href*="/mod/"]')
            if not a: continue
            m = re.search(r"/mod/([a-z0-9]+)/view\.php\?id=(\d+)", a["href"])
            if not m: continue
            mod, aid = m.groups()
            if (mod, aid) in seen: continue
            seen.add((mod, aid))
            n = li.select_one(".instancename")
            title = n.get_text(" ", strip=True) if n else ""
            out.append({"section": sname, "mod": mod, "id": aid, "title": title})
    return out

if __name__ == "__main__":
    s = sess()
    cid = sys.argv[1] if len(sys.argv) > 1 else "47614"
    for a in activities(s, cid):
        if a["mod"] in ("assign", "quiz", "turnitintooltwo", "folder", "resource"):
            print(f'{a["section"][:28]:28s} {a["mod"]:16s} id={a["id"]:9s} {a["title"][:60]}')
