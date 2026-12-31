#!/usr/bin/env python3
"""End-to-end research packet: Obscura fetch -> extract metadata -> verify citations.

Demonstrates the combined stack on any topic.
"""
from __future__ import annotations
import json, re, subprocess, sys, time
from urllib.parse import quote
from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9222"
SKILL_SCRIPT = "/tmp/work/installtest/.agents/skills/citation-verification/scripts/verify_citations.py"

ARXIV_RE = re.compile(r'arxiv\.org/abs/([0-9]{4}\.[0-9]{4,5})')
DOI_RE = re.compile(r'\b(10\.\d{4,9}/[-._;()/:a-zA-Z0-9]+)\b')
YEAR_RE = re.compile(r'\(([12]\d{3})\)')

def fetch_many(urls):
    out = {}
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp(CDP)
        ctx = b.contexts[0]
        for u in urls:
            pg = ctx.new_page()
            try:
                pg.goto(u, wait_until="domcontentloaded", timeout=30000)
                pg.wait_for_timeout(1000)
                out[u] = {
                    "title": pg.title(),
                    "text": pg.evaluate("() => document.body ? document.body.innerText : ''"),
                    "doi": pg.evaluate("() => { const m = document.querySelector('a[href*=\"doi.org/10.\"]'); return m ? m.href : ''; }"),
                    "authors": pg.evaluate("() => { const m = document.querySelector('.authors a'); return m ? m.innerText : ''; }"),
                }
            except Exception as e:
                out[u] = {"error": str(e)[:120]}
            finally:
                pg.close()
        b.close()
    return out

def to_bib(records):
    lines = ["% auto-generated from Obscura-fetched pages", ""]
    for key, r in records.items():
        if "error" in r:
            continue
        title = re.sub(r"^\[\d{4}\.\d{4,5}\]\s*", "", r.get("title", "")).strip()
        doi = (r.get("doi") or "").replace("https://doi.org/", "").split("?")[0].strip()
        if not doi:
            m = DOI_RE.search(r.get("text", ""))
            doi = m.group(1) if m else ""
        yr = ""
        ym = YEAR_RE.search(r.get("text", "")[:3000])
        if ym: yr = ym.group(1)
        au = r.get("authors", "").strip()
        bkey = re.sub(r"[^a-zA-Z0-9]", "", key.rsplit("/",1)[-1]) or "ref"
        entry = f"@article{{{bkey},\n  title={{{title}}},"
        if au: entry += f"\n  author={{{au}}},"
        if yr: entry += f"\n  year={{{yr}}},"
        if doi: entry += f"\n  doi={{{doi}}},"
        entry += "\n}\n"
        lines.append(entry)
    return "\n".join(lines)

if __name__ == "__main__":
    topic = sys.argv[1] if len(sys.argv) > 1 else "transformer attention"
    # Step 1: discover candidates from arXiv API (free, no key)
    # AND-join terms; fall back to a quoted phrase if AND yields nothing
    terms = [t for t in topic.split() if len(t) > 2]
    q = quote(' AND '.join(f'all:{t}' for t in terms)) if terms else quote(topic)
    import urllib.request
    api = f"https://export.arxiv.org/api/query?search_query={q}&start=0&max_results=5&sortBy=relevance"
    feed = urllib.request.urlopen(api, timeout=30).read().decode()
    ids = re.findall(r'<id>http://arxiv.org/abs/([^<]+)</id>', feed)
    ids = [re.sub(r'v\d+$','',i) for i in ids if re.match(r'^\d{4}\.\d{4,5}', i)][:4]
    print(f"topic={topic!r} -> arXiv candidates: {ids}")
    urls = [f"https://arxiv.org/abs/{i}" for i in ids]
    # Step 2: fetch through Obscura
    t0 = time.time()
    recs = fetch_many(urls)
    print(f"fetched {len(recs)} pages via Obscura in {(time.time()-t0):.1f}s")
    for u, r in recs.items():
        print(f"   {u.rsplit('/',1)[-1]:12s} {'ERR' if 'error' in r else str(len(r.get('text','')))+' chars'}")
    # Step 3: build .bib
    bib = to_bib(recs)
    open("packet.bib","w").write(bib)
    print("\n--- generated .bib ---")
    print(bib)
    # Step 4: verify with the skill
    print("--- citation-verification on the Obscura-derived packet ---")
    p = subprocess.run([sys.executable, SKILL_SCRIPT, "packet.bib"], capture_output=True, text=True, timeout=300)
    print(p.stdout)
    print(p.stderr[-400:] if p.stderr else "")
