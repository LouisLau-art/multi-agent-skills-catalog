#!/usr/bin/env python3
"""Fetch specific Moodle activities by id into an existing course folder."""
import re, sys, time
from pathlib import Path
import requests
from bs4 import BeautifulSoup
from fetch_one import sess, BASE, UA

def grab(s, mod, aid, dest):
    url = f"{BASE}/mod/{mod}/view.php?id={aid}"
    if mod == "resource":
        r = s.get(url, timeout=90, allow_redirects=False)
        loc = r.headers.get("Location","")
        if "pluginfile.php" in loc:
            return download(s, loc if loc.startswith("http") else BASE+loc, dest)
        r = s.get(url, timeout=90)
    else:
        r = s.get(url, timeout=90)
    soup = BeautifulSoup(r.text, "html.parser")
    got = 0
    for a in soup.select('a[href*="pluginfile.php"]'):
        got += download(s, a["href"], dest)
    return got

def download(s, url, dest):
    if url.startswith("/"): url = BASE + url
    r = s.get(url, timeout=180)
    if r.status_code != 200 or "text/html" in r.headers.get("Content-Type","") and "pluginfile" in url:
        print("   skip", url[:80]); return 0
    cd = r.headers.get("Content-Disposition","")
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)\"?", cd)
    name = m.group(1) if m else urlparse_name(url)
    name = re.sub(r'[<>:"/\\|?*]', "_", name).strip()
    p = Path(dest)/name
    i = 1
    while p.exists() and p.stat().st_size != len(r.content):
        p = Path(dest)/f"{Path(name).stem}_{i}{Path(name).suffix}"; i += 1
    p.write_bytes(r.content)
    print(f"   saved {name} ({len(r.content)//1024} KB)")
    return 1

def urlparse_name(url):
    from urllib.parse import unquote, urlparse
    return unquote(urlparse(url).path.rsplit("/",1)[-1]) or "file"

if __name__ == "__main__":
    s = sess()
    crawl = Path("/home/louis/Downloads/UOW_Moodle_Crawl")
    jobs = [
        ("CSCI946_Big_Data_Analytics", "folder", 4611478),
        ("CSIT985_Strategic_Network_Design", "folder", 4611515),
        ("CSIT985_Strategic_Network_Design", "folder", 4611516),
        ("CSIT884_Web_Development", "resource", 4611394),
    ]
    for folder, mod, aid in jobs:
        dest = crawl/folder/"files"
        print(f"{folder} / {mod} {aid}")
        grab(s, mod, aid, dest)
        time.sleep(0.4)
