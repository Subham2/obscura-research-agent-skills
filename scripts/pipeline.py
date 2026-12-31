#!/usr/bin/env python3
"""End-to-end research packet: Obscura fetch -> extract metadata -> verify citations.

    python3 pipeline.py "graph neural network molecule"

Architecture (why it is split this way):
  * arXiv Atom API  -> authoritative structured metadata (title, authors, year, publisher DOI)
  * Obscura / CDP   -> the rendered DOM (journal reference, DOI link, page text) -- what curl cannot do
  * citation-verification -> proves every reference resolves before the packet is used

Requirements:
  ./obscura serve --port 9222          # Obscura CDP server
  pip install playwright                # CDP client; no browser download needed
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote

CDP_DEFAULT = "http://127.0.0.1:9222"
ATOM = {"a": "http://www.w3.org/2005/Atom"}
ARXIV = {"x": "http://arxiv.org/schemas/atom"}
UA = "research-agent-skills-pipeline/1.0 (Obscura + citation-verification integration)"

# Where the citation-verification skill may live. First hit wins.
SKILL_SUBDIR = Path(".agents/skills/citation-verification/scripts/verify_citations.py")
DOI_RE = re.compile(r"10\.\d{4,9}/[-._;()/:a-zA-Z0-9]+")


def find_verifier(explicit):
    """Locate verify_citations.py without assuming a sandbox-local absolute path.

    Order: --skill-script -> $CITATION_VERIFY_SCRIPT -> vendored sibling copy ->
    .agents/skills/... (repo-local or $HOME) -> give up.
    """
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("CITATION_VERIFY_SCRIPT")
    if env:
        candidates.append(Path(env))
    here = Path(__file__).resolve().parent
    candidates.append(here / "verify_citations.py")          # vendored next to this script
    for root in (here.parent, Path.cwd(), Path.home()):
        candidates.append(root / SKILL_SUBDIR)
    for base in (here, Path.cwd()):                         # walk up looking for .agents/skills/...
        for parent in list(base.parents)[:4]:
            candidates.append(parent / SKILL_SUBDIR)
    for c in candidates:
        try:
            if c.is_file():
                return str(c.resolve())
        except OSError:
            continue
    return None


def arxiv_candidates(topic, max_results):
    """Structured metadata from the keyless arXiv Atom API."""
    terms = [t for t in re.split(r"\s+", topic.strip()) if len(t) > 2]
    query = " AND ".join("all:" + t for t in terms) if terms else topic.strip()
    url = ("https://export.arxiv.org/api/query?search_query=" + quote(query)
           + "&start=0&max_results=%d&sortBy=relevance" % max_results)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    feed = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
    out = []
    root = ET.fromstring(feed)
    for entry in root.findall("a:entry", ATOM):
        abs_url = entry.findtext("a:id", "", ATOM)
        m = re.search(r"abs/(\d{4}\.\d{4,5})", abs_url)
        if not m:
            continue
        aid = m.group(1)                       # version suffix already excluded by the regex
        title = " ".join(entry.findtext("a:title", "", ATOM).split())
        authors = [" ".join((a.findtext("a:name", "", ATOM) or "").split())
                   for a in entry.findall("a:author", ATOM)]
        published = (entry.findtext("a:published", "", ATOM) or "")[:4]
        doi = (entry.findtext("x:doi", "", ARXIV) or "").strip()
        out.append({"id": aid,
                    "url": "https://arxiv.org/abs/" + aid,
                    "title": title,
                    "authors": authors,
                    "year": published,
                    "api_doi": doi})
    return out


def fetch_via_obscura(urls, cdp, timeout):
    """Render each URL in Obscura and pull the DOM facts only a browser can see."""
    from playwright.sync_api import sync_playwright

    rendered = {}
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp)
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        for url in urls:
            page = ctx.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
                page.wait_for_timeout(1200)
                rendered[url] = {
                    "ok": True,
                    "title": page.title(),
                    "text": page.evaluate("() => document.body ? document.body.innerText : ''"),
                    "doi": page.evaluate(
                        """() => {
                            const a = document.querySelector('a[href*="doi.org/10."]');
                            return a ? a.href : '';
                        }"""),
                    "journal_ref": page.evaluate(
                        """() => {
                            const el = document.querySelector('.jref');
                            return el ? el.innerText.trim() : '';
                        }"""),
                }
            except Exception as exc:
                rendered[url] = {"ok": False, "error": str(exc)[:160]}
            finally:
                page.close()
        browser.close()
    return rendered


def build_bib(records, rendered):
    lines = ["% auto-generated by scripts/pipeline.py",
             "% metadata: arXiv Atom API | DOI + journal ref: Obscura-rendered DOM",
             ""]
    for rec in records:
        page = rendered.get(rec["url"], {})
        title = rec["title"]
        authors = rec["authors"]
        year = rec["year"]
        doi = rec.get("api_doi") or ""
        if not doi and page.get("ok"):
            raw = (page.get("doi") or "").replace("https://doi.org/", "").split("?")[0].strip()
            if raw:
                doi = raw
        if not doi and page.get("ok"):
            m = DOI_RE.search(page.get("text", "")[:4000])
            doi = m.group(1).rstrip(".") if m else ""
        if not year and page.get("ok"):
            m = re.search(r"Submitted on \d{1,2} [A-Za-z]+ (\d{4})", page.get("text", "")[:4000])
            year = m.group(1) if m else ""
        key = rec["id"].replace(".", "")
        entry = "@article{" + key + ",\n  title={" + title + "},"
        if authors:
            entry += "\n  author={" + " and ".join(authors) + "},"
        if year:
            entry += "\n  year={" + year + "},"
        if doi:
            entry += "\n  doi={" + doi + "},"
        if page.get("ok") and page.get("journal_ref"):
            entry += "\n  note={Journal reference: " + page["journal_ref"] + "},"
        entry += "\n}\n"
        lines.append(entry)
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Obscura + citation-verification research pipeline")
    ap.add_argument("topic", nargs="?", default="transformer attention",
                    help="research topic, e.g. 'graph neural network molecule'")
    ap.add_argument("--cdp", default=CDP_DEFAULT, help="Obscura CDP endpoint (default " + CDP_DEFAULT + ")")
    ap.add_argument("--max-results", type=int, default=4, help="arXiv candidates to fetch (default 4)")
    ap.add_argument("--out", default="packet.bib", help="output .bib path (default packet.bib)")
    ap.add_argument("--skill-script", default=None,
                    help="explicit path to verify_citations.py (else auto-discovered)")
    ap.add_argument("--timeout", type=int, default=30, help="per-page timeout in seconds")
    args = ap.parse_args()

    try:
        records = arxiv_candidates(args.topic, args.max_results)
    except Exception as exc:
        print("arxiv API failed: " + str(exc), file=sys.stderr)
        return 2
    if not records:
        print("no arXiv candidates for " + repr(args.topic), file=sys.stderr)
        return 2
    print("topic=" + repr(args.topic) + " -> arXiv candidates: " + str([r["id"] for r in records]))

    t0 = time.time()
    rendered = fetch_via_obscura([r["url"] for r in records], args.cdp, args.timeout)
    ok = sum(1 for r in rendered.values() if r.get("ok"))
    print("fetched %d pages via Obscura (%d rendered) in %.1fs" % (len(rendered), ok, time.time() - t0))
    for url, page in rendered.items():
        tail = url.rsplit("/", 1)[-1]
        state = ("ERR " + page.get("error", "")) if not page.get("ok") else (str(len(page.get("text", ""))) + " chars")
        print("   %-12s %s" % (tail, state))

    bib = build_bib(records, rendered)
    Path(args.out).write_text(bib, encoding="utf-8")
    print("\n--- " + args.out + " ---\n" + bib)

    verifier = find_verifier(args.skill_script)
    if not verifier:
        print("verify_citations.py not found. Install the skill:\n"
              "  npx skills add KalarisLabs/research-agent-skills --skill citation-verification\n"
              "or point at it explicitly: --skill-script /path/to/verify_citations.py", file=sys.stderr)
        return 3
    print("--- citation-verification (" + verifier + ") ---")
    proc = subprocess.run([sys.executable, verifier, args.out],
                          capture_output=True, text=True, timeout=600)
    print(proc.stdout)
    if proc.stderr:
        print(proc.stderr[-400:])
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())

