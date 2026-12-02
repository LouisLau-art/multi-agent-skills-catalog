#!/usr/bin/env python3
"""
Crawl UOW Moodle courses for exam revision.

Reads auth.json (cookies exported from the logged-in Chrome session) and saves,
for every enrolled course:
  - every downloadable file (PDF / PPTX / DOCX / images ...) under files/
  - a Markdown note for every text-bearing activity (page, url, assignment,
    quiz, forum, book) under notes/
  - an INDEX.md listing everything with links and sizes

Run:  python3 crawl_moodle.py
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, unquote, urlparse

import requests
from bs4 import BeautifulSoup

BASE = "https://moodle.uowplatform.edu.au"
HOME = Path.home()
ROOT = Path(os.environ.get("MOODLE_OUT", HOME / "Downloads" / "UOW_Moodle_Crawl"))
AUTH = Path(os.environ.get("MOODLE_AUTH", HOME / "Downloads" / "UOW_Moodle" / "auth.json"))
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/160.0.0.0 Safari/537.36")

def discover_courses(s):
    """Read the enrolled-course list from Moodle and return [(folder_name, id)]."""
    r = s.get(f"{BASE}/my/courses.php", timeout=60)
    soup = BeautifulSoup(r.text, "html.parser")
    out, seen = [], set()
    for a in soup.select('a[href*="course/view.php?id="]'):
        m = re.search(r"course/view\.php\?id=(\d+)", a["href"])
        if not m:
            continue
        cid = m.group(1)
        if cid in seen:
            continue
        name = a.get_text(" ", strip=True)
        name = re.sub(r"^Site name\s*", "", name).strip()
        if not name:
            continue
        seen.add(cid)
        short = re.sub(r"\s*\(.*?\)\s*", " ", name).strip()      # drop "(JI126)"
        parts = short.split()
        code = parts[0] if parts else f"course{cid}"
        rest = "_".join(re.sub(r"[^A-Za-z0-9]+", "", w) for w in parts[1:] if w)[:60]
        out.append((f"{code}_{rest}".strip("_") or f"course{cid}", cid))
    return out

SKIP_MODS = {"groupselect", "choicegroup"}


def make_session():
    st = json.load(open(AUTH))
    cookies = st.get("cookies", st)
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    for c in cookies:
        domain = c.get("domain", "")
        if "uowplatform" in domain or "uow.edu.au" in domain:
            s.cookies.set(c["name"], c["value"], domain=domain,
                          path=c.get("path", "/"))
    return s


def safe(name, maxlen=90):
    name = re.sub(r'[<>:"/\\|?*\n\r\t]+', "_", name).strip(" ._")
    name = re.sub(r"\s+", " ", name)
    return (name or "untitled")[:maxlen]


def html_to_md(html):
    if not html or not html.strip():
        return ""
    p = subprocess.run(["pandoc", "-f", "html", "-t", "gfm", "--wrap=none"],
                       input=html, capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else BeautifulSoup(html, "html.parser").get_text("\n", strip=True)


def clean_main(soup):
    """Return the inner HTML of the main content region, without nav chrome."""
    for sel in ("#region-main", "div[role=main]", "#page-content", "main"):
        node = soup.select_one(sel)
        if node:
            for junk in node.select("nav, .activity-navigation, .breadcrumb, script, style, "
                                    "form[action*='comment'], .comment-area, .urlselect"):
                junk.decompose()
            return node.decode_contents()
    return soup.body.decode_contents() if soup.body else ""


def file_links(soup):
    out = []
    for a in soup.select('a[href*="pluginfile.php"]'):
        href = a["href"]
        name = a.get_text(" ", strip=True) or unquote(urlparse(href).path.rsplit("/", 1)[-1])
        out.append((name, href))
    # some resources expose the file only through an object/iframe
    for tag in soup.select('object[data*="pluginfile.php"], iframe[src*="pluginfile.php"]'):
        src = tag.get("data") or tag.get("src")
        name = unquote(urlparse(src).path.rsplit("/", 1)[-1])
        out.append((name, src))
    seen, uniq = set(), []
    for n, h in out:
        if h not in seen:
            seen.add(h)
            uniq.append((n, h))
    return uniq


def download(s, url, dest_dir, name_hint=None):
    """Download a pluginfile URL; returns (path, size) or (None, 0)."""
    r = s.get(url, timeout=120, stream=True)
    if r.status_code != 200:
        return None, 0
    ctype = r.headers.get("Content-Type", "")
    if "text/html" in ctype and "pluginfile" in url:
        return None, 0            # login/redirect page, not a real file
    cd = r.headers.get("Content-Disposition", "")
    fname = None
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)\"?", cd)
    if m:
        fname = unquote(m.group(1).strip())
    if not fname:
        fname = unquote(urlparse(url).path.rsplit("/", 1)[-1]) or name_hint or "file"
    if not Path(fname).suffix and name_hint:
        fname = f"{name_hint}{Path(fname).suffix}"
    dest = dest_dir / safe(fname, 120)
    i = 1
    while dest.exists():
        dest = dest_dir / f"{safe(Path(fname).stem, 100)}_{i}{Path(fname).suffix}"
        i += 1
    size = 0
    with open(dest, "wb") as f:
        for chunk in r.iter_content(65536):
            f.write(chunk)
            size += len(chunk)
    return dest, size


def crawl_course(s, label, cid):
    cdir = ROOT / label
    files_dir = cdir / "files"
    notes_dir = cdir / "notes"
    for d in (files_dir, notes_dir):
        d.mkdir(parents=True, exist_ok=True)

    r = s.get(f"{BASE}/course/view.php?id={cid}", timeout=60)
    soup = BeautifulSoup(r.text, "html.parser")
    page_title = soup.title.get_text(strip=True) if soup.title else label
    main = soup.select_one("#region-main") or soup
    heading = main.select_one("h1")
    course_name = heading.get_text(" ", strip=True) if heading else label
    print(f"\n=== {label} — {course_name} ===")

    tree = []          # ordered structure for INDEX.md
    seen_urls = set()

    for sec in soup.select("li.section"):
        sec_name = ""
        h = sec.select_one(".sectionname, h3")
        if h:
            sec_name = h.get_text(" ", strip=True)
        # inline labels / summaries
        texts = [clean_main_el for clean_main_el in []]
        activities = []
        for li in sec.select("li.activity"):
            link = li.select_one('a[href*="/mod/"]')
            if not link:
                continue
            href = link["href"]
            m = re.search(r"/mod/([a-z0-9]+)/view\.php\?id=(\d+)", href)
            if not m:
                continue
            mod, aid = m.group(1), m.group(2)
            name_el = li.select_one(".instancename")
            title = name_el.get_text(" ", strip=True) if name_el else ""
            title = re.sub(r"\s*(File|Folder|Assignment|Quiz|Forum|Page|URL|Book|File)$", "", title).strip() or f"{mod}-{aid}"
            # strip the trailing accessibility span text
            title = re.sub(r"\s*[A-Za-z]+$", "", title).strip() if title.endswith(("File",)) else title
            activities.append({"mod": mod, "id": aid, "title": title, "href": href})
        if activities:
            tree.append({"section": sec_name or "(General)", "activities": activities})

    # fetch each activity
    idx_lines = [f"# {course_name}", "",
                 f"Course page: {BASE}/course/view.php?id={cid}", ""]
    total_files = total_bytes = 0

    for block in tree:
        idx_lines.append(f"## {block['section']}")
        idx_lines.append("")
        for act in block["activities"]:
            mod, aid, title, href = act["mod"], act["id"], act["title"], act["href"]
            key = (mod, aid)
            if key in seen_urls:
                continue
            seen_urls.add(key)
            if mod in SKIP_MODS:
                idx_lines.append(f"- *{title}* ({mod}) — skipped (no content)")
                continue

            slack = 0.35
            try:
                # resource: follow the redirect to the real file
                if mod == "resource":
                    rr = s.get(href, timeout=90, allow_redirects=False)
                    loc = rr.headers.get("Location", "")
                    if loc and "pluginfile.php" in loc:
                        p, size = download(s, urljoin(BASE, loc), files_dir, title)
                        if p:
                            total_files += 1
                            total_bytes += size
                            idx_lines.append(f"- **{title}** — `files/{p.name}` ({size//1024} KB)")
                        else:
                            idx_lines.append(f"- **{title}** — download failed")
                    else:
                        page = s.get(href, timeout=90)
                        psoup = BeautifulSoup(page.text, "html.parser")
                        got = file_links(psoup)
                        if got:
                            for n, h2 in got:
                                p, size = download(s, h2, files_dir, title)
                                if p:
                                    total_files += 1
                                    total_bytes += size
                                    idx_lines.append(f"- **{title}** — `files/{p.name}` ({size//1024} KB)")
                        else:
                            md = html_to_md(clean_main(psoup)).strip()
                            np = notes_dir / safe(f"{title}", 80).with_suffix(".md") if False else notes_dir / (safe(title, 80) + ".md")
                            np.write_text(f"# {title}\n\nSource: {href}\n\n{md}\n")
                            idx_lines.append(f"- **{title}** — `notes/{np.name}` (no file, page text)")
                    time.sleep(slack)
                    continue

                page = s.get(href, timeout=90)
                psoup = BeautifulSoup(page.text, "html.parser")

                if mod == "folder":
                    got = file_links(psoup)
                    sub = re.findall(r'href="([^"]*folder/view\.php\?id=\d+[^"]*)"', page.text)
                    for n, h2 in got:
                        p, size = download(s, h2, files_dir, title)
                        if p:
                            total_files += 1
                            total_bytes += size
                            idx_lines.append(f"- **{title}** / {p.name} — `files/{p.name}` ({size//1024} KB)")
                    if not got:
                        idx_lines.append(f"- **{title}** (folder) — no files found")
                    time.sleep(slack)
                    continue

                if mod == "url":
                    a = psoup.select_one("div.urlworkaround a, .resourceworkaround a, #region-main a[href^=http]")
                    target = a["href"] if a else ""
                    np = notes_dir / (safe(title, 80) + "_URL.md")
                    np.write_text(f"# {title}\n\nExternal link: {target}\n\nMoodle: {href}\n")
                    idx_lines.append(f"- **{title}** — external: {target}")
                    time.sleep(slack)
                    continue

                if mod == "forum":
                    idx_lines.append(f"- **{title}** — forum index: {href}")
                    fpage = psoup
                    disc = fpage.select('a[href*="/mod/forum/discuss.php?d="]')
                    posts_md = []
                    for i, a in enumerate(disc[:12]):
                        durl = a["href"]
                        dp = s.get(durl, timeout=90)
                        dsoup = BeautifulSoup(dp.text, "html.parser")
                        body = dsoup.select_one("#region-main")
                        if body:
                            for junk in body.select("nav, .forum-post-actions, .post-actions, script, style"):
                                junk.decompose()
                            posts_md.append(f"## {a.get_text(' ', strip=True)}\n\n"
                                            f"{html_to_md(body.decode_contents()).strip()}\n")
                        time.sleep(0.2)
                    np = notes_dir / (safe(title, 80) + "_FORUM.md")
                    np.write_text(f"# {title} (forum)\n\nSource: {href}\n\n" + "\n---\n\n".join(posts_md))
                    idx_lines.append(f"- **{title}** — `notes/{np.name}` ({len(posts_md)} discussions)")
                    time.sleep(slack)
                    continue

                # page / book / assign / quiz / lesson / scorm / h5p / label-like
                md = html_to_md(clean_main(psoup)).strip()
                got = file_links(psoup)
                np = notes_dir / (safe(f"{title}_{mod}", 90) + ".md")
                np.write_text(f"# {title} ({mod})\n\nSource: {href}\n\n{md}\n")
                idx_lines.append(f"- **{title}** ({mod}) — `notes/{np.name}`")
                for n, h2 in got:
                    p, size = download(s, h2, files_dir, title)
                    if p:
                        total_files += 1
                        total_bytes += size
                        idx_lines.append(f"  - attachment: `files/{p.name}` ({size//1024} KB)")
                time.sleep(slack)

            except Exception as exc:      # keep going, record the failure
                idx_lines.append(f"- **{title}** ({mod}) — ERROR {type(exc).__name__}: {exc}")
        idx_lines.append("")

    summary = (f"\n**Collected:** {total_files} files, "
               f"{total_bytes/1048576:.1f} MB, "
               f"{len(list(notes_dir.glob('*.md')))} notes\n")
    idx_lines.insert(3, summary)
    (cdir / "INDEX.md").write_text("\n".join(idx_lines))
    print(f"  files={total_files} bytes={total_bytes/1048576:.1f}MB notes={len(list(notes_dir.glob('*.md')))}")
    return {"label": label, "name": course_name, "id": cid,
            "files": total_files, "bytes": total_bytes,
            "notes": len(list(notes_dir.glob("*.md")))}


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    s = make_session()
    courses = discover_courses(s)
    if not courses:
        sys.exit("No courses found — is auth.json a logged-in Moodle session?")
    only = os.environ.get("MOODLE_ONLY", "").lower()
    if only:
        courses = [c for c in courses if only in c[0].lower()]
    print("Courses:", ", ".join(f"{l}({i})" for l, i in courses))
    results = []
    for label, cid in courses:
        try:
            results.append(crawl_course(s, label, cid))
        except Exception as exc:
            print(f"!! {label} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
    # global index
    lines = ["# UOW Moodle crawl — exam revision pack", "",
             "Source: https://moodle.uowplatform.edu.au (logged-in session)", ""]
    for r in results:
        lines.append(f"## {r['name']}")
        lines.append(f"- folder: `{r['label']}/` — {r['files']} files, "
                     f"{r['bytes']/1048576:.1f} MB, {r['notes']} notes")
        lines.append(f"- index: `{r['label']}/INDEX.md`")
        lines.append("")
    (ROOT / "README.md").write_text("\n".join(lines))
    print("\nDone:", ROOT)


if __name__ == "__main__":
    main()