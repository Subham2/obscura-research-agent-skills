#!/usr/bin/env python3
"""Obscura-backed research fetcher for the research-agent-skills pipeline.

Drop-in replacement for a curl-based fetch when a source needs JavaScript
rendering. Uses Obscura's CDP server (start with: obscura serve --port 9222).

Usage:
  obscura_fetch.py <url> [--selector CSS] [--json] [--timeout 30]
  obscura_fetch.py --batch urls.txt [--concurrency 8]
"""
from __future__ import annotations
import argparse, json, re, sys, time
from urllib.parse import quote

CDP = "http://127.0.0.1:9222"

def strip_html(s: str) -> str:
    s = re.sub(r"<script.*?</script>|<style.*?</style>", " ", s, flags=re.S | re.I)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)).strip()

def fetch_one(page, url, selector=None, timeout=30):
    t0 = time.time()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=int(timeout) * 1000)
        page.wait_for_timeout(1200)          # let client-side rendering settle
        title = page.title()
        if selector:
            el = page.query_selector(selector)
            content = el.inner_text() if el else ""
        else:
            content = page.evaluate("() => document.body ? document.body.innerText : ''")
        return {
            "url": url, "ok": True, "title": title,
            "text": content, "chars": len(content),
            "elapsed_ms": int((time.time() - t0) * 1000),
        }
    except Exception as e:
        return {"url": url, "ok": False, "error": str(e)[:200],
                "elapsed_ms": int((time.time() - t0) * 1000)}

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?")
    ap.add_argument("--batch")
    ap.add_argument("--selector")
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    from playwright.sync_api import sync_playwright
    urls = [a.url] if a.url else [l.strip() for l in open(a.batch) if l.strip() and not l.startswith("#")]
    results = []
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp(CDP)
        ctx = b.contexts[0]
        pages = [ctx.new_page() for _ in urls[: a.concurrency]]
        for pg, u in zip(pages, urls):
            results.append(fetch_one(pg, u, a.selector, a.timeout))
        for pg in pages:
            pg.close()
        b.close()
    if a.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
    else:
        for r in results:
            print(f"[{r['elapsed_ms']:>6}ms] {r['url']}\n    {r.get('title', r.get('error',''))[:90]}  ({r.get('chars',0)} chars)")
            if r.get("text"):
                print("    " + r["text"][:300].replace(chr(10), " "))
    return 0

if __name__ == "__main__":
    sys.exit(main())
