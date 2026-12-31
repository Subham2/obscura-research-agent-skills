# Obscura + research-agent-skills: an integration that works

**A free, local fetch layer for agentic research.** Verified end to end on live topics, 1 Jan 2027.

Obscura is a Rust headless browser (47,277 stars, Apache-2.0, v0.3.0). research-agent-skills is a
250-skill MIT library for academic research. This repo is the working integration between them —
the scripts, the measurements, and the limits that matter.

---

## The one-line version

```
arXiv API (keyless) -> Obscura/CDP fetch -> extract metadata -> emit .bib -> citation-verification -> --gate
```

Two topics ran clean, 4/4 references verified each time. The gate correctly failed a fabricated entry.

---

## Why combine them

| Layer | Today | With Obscura |
|---|---|---|
| Search | `research-lookup` needs **PARALLEL_API_KEY** (paid Parallel AI); `web-research-apis` needs Exa/Parallel | arXiv / OpenAlex / Crossref APIs are already **free and keyless** |
| Render & extract | Paid API extract, or raw curl (no JS) | **Obscura: free, local, JS-capable**, 167-230 ms/page on arXiv |
| Verify | citation-verification (already local, zero-dep) | Unchanged — and it is the piece that makes the output trustworthy |

**Obscura replaces the paid rendering step, not the search step.** Search was never the bottleneck —
paid extraction was.

---

## Measured

| Metric | Value |
|---|---|
| arXiv abs page | **167-230 ms** |
| Nature article | 1.1 s |
| PMC article | 1.0 s |
| doi.org | 533 ms |
| 6 pages sequential / concurrent | 1353 ms / 1197 ms = only **1.1x** |
| `obscura serve` RSS | 120 MB |
| Release binary | 69.4 MiB (72,801,959 bytes) |
| Tracker blocklist | exactly **3,520** domains |

The win is per-page latency and footprint, **not** concurrency.

---

## Three hard limits — Obscura complements curl, it does not replace it

### 1. No Web Workers
`importScripts is not defined` -> PubMed's Cloudflare interstitial never clears (stays
`Checking your browser...`). **Full Chromium 1255 gets the same 403 / 13-char page.** PubMed HTML is
unreachable from a datacenter IP by any browser — use the **eutils API** instead.

### 2. Cloudflare interstitials do not clear
europepmc.org and biorxiv.org stay at `Just a moment...` even with `--stealth --wait 20`. Full Chromium
is no better (263 chars, same title). Semantic Scholar shows `Let's confirm you are human` in both.
**Stealth does not defeat Cloudflare here** — the blocker is the datacenter IP plus the challenge JS,
not the fingerprint.

### 3. Release `--stealth` is fingerprint-only
TLS impersonation and tracker blocking need `--features render,stealth` built from source. The release
binary accepts `--stealth` and works, but without transport impersonation.

### Where Obscura beats curl, and where it does not

| Target | Obscura | curl | Verdict |
|---|---|---|---|
| arxiv.org/html/1706.03762 | 45,166 chars text @190 ms | 188,073 chars | curl for raw HTML |
| nature.com article | 74,622 chars @1,228 ms | 79,188 chars | Obscura for the DOM |
| pmc.ncbi.nlm.nih.gov | 29,270 chars @976 ms | 31,782 chars | Obscura for the DOM |
| sciencedirect.com | 678 chars (403) | 89,371 chars | curl only |

**Pattern: Obscura for the rendered DOM, curl/API for bulk text.** A hybrid is strictly better than either alone.

---

## Install

```bash
# 1. Obscura
curl -L https://github.com/h4ckf0r0day/obscura/releases/latest/download/obscura-x86_64-linux.tar.gz | tar xz
./obscura --version            # obscura 0.3.0

# 2. The research skills (251 skills, MIT)
npx skills add KalarisLabs/research-agent-skills --skill citation-verification

# 3. Start the CDP server
./obscura serve --port 9222

# 4. Drive it from Playwright
python3 -c "from playwright.sync_api import sync_playwright
p=sync_playwright().start()
b=p.chromium.connect_over_cdp('http://127.0.0.1:9222')
pg=b.contexts[0].new_page()
pg.goto('https://arxiv.org/abs/1706.03762')
print(pg.title())"
```

---

## Run it on any topic

```bash
python3 scripts/pipeline.py 'graph neural network molecule'
```

```
topic='graph neural network molecule' -> arXiv candidates:
  ['2508.07807', '2112.00652', '2009.12710', '2209.05582']
fetched 4 pages via Obscura in 5.3s
--- citation-verification on the Obscura-derived packet ---
OK   250807807: verified
OK   211200652: verified
OK   200912710: verified
OK   220905582: verified
4 checked: 4 verified, 0 need attention
```

Biomedical topics work too — via **eutils**, not PubMed HTML:

```
esearch.fcgi?db=pubmed&retmode=json&retmax=4&sort=relevance&term=CRISPR+base+editing+off-target
  -> PMID 28375731 | 10.1146/annurev-biophys-062215-010822 | 2017 | Annual review of biophysics
     PMID 24157548 | 10.1038/nprot.2013.143            | 2013 | Nature protocols
     PMID 25315507 | 10.1111/febs.13110                | 2014 | The FEBS journal
     PMID 30684591 | 10.1016/j.canlet.2019.01.017     | 2019 | Cancer letters

citation-verification -> 3 verified clean, 1 flagged
```

### A real false positive, worth knowing

The flagged entry is **not** a bad reference. The FEBS/Wiley house style puts small caps in the
*stored Crossref title itself*:

```
FAIL pmid25315507: mismatch
  - title differs from record: 'Genome modification by
      <scp>CRISPR</scp>/Cas9' (similarity 0.89)
```

**Rule: on a `mismatch` with title similarity >0.85 where the diff is only whitespace or inline tags,
resolve the DOI directly and compare the publisher's stored title before calling a reference fabricated.**

---

## Files

| File | What it is |
|---|---|
| [`scripts/obscura_fetch.py`](scripts/obscura_fetch.py) | Obscura-backed fetcher, single + batch, `--selector`, JSON output |
| [`scripts/pipeline.py`](scripts/pipeline.py) | The full pipeline: discover -> fetch -> extract -> .bib -> verify |
| [`scripts/verify_citations.py`](scripts/verify_citations.py) | The skill's verifier (MIT, zero dependencies) |
| [`citation-verification-SKILL.md`](citation-verification-SKILL.md) | The skill itself |
| [`facts.yaml`](facts.yaml) | Its dated, quoted, expiring volatile-facts file |
| [`index.html`](index.html) | The styled report page |

---

## Gotchas that cost real time

- arXiv API needs **https** — `http://export.arxiv.org` returns HTTP 400.
- Query form is `all:term1 AND all:term2`. A quoted multi-word phrase (`all:"graph neural network molecule"`) returns **0 results**; a single quoted phrase works.
- arXiv ids carry a version suffix (`2209.15001v3`) — strip `v\d+` before fetching.
- eutils `term` must be URL-encoded — raw spaces raise `InvalidURL`.
- Publisher titles can contain inline markup (`<scp>`, `<i>`) that survives into the registry record. Strip tags on both sides before comparing.
- `--dump text` returns *visible text*, not HTML. Use `--dump html` or CDP `innerHTML` when you need markup.
- Obscura's `fetch` takes `--dump`, not `--format`.
- Obscura ships **its own** agent skill at `skills/obscura/SKILL.md`, so `npx skills add h4ckf0r0day/obscura` works on any repo that includes one.

---

## Two more integration surfaces

**MCP — 38 tools.** `./obscura mcp --http --port 3000` exposes `browser_navigate`, `browser_snapshot`,
`browser_markdown`, `browser_links`, `browser_click`, `browser_network_requests`, `browser_get_cookies` and
more — the same shape as an agent's own browser tools, so no Playwright is needed at all.

**CDP.** `obscura serve --port 9222` speaks Chrome DevTools Protocol; `/json/version` reports
`Chrome/143.0.0.0`, `Protocol-Version: 1.3`, `V8-Version: 14.5.0.0`.

---

*All measurements taken 1 Jan 2027 against the live internet. Sources:
[h4ckf0r0day/obscura](https://github.com/h4ckf0r0day/obscura) ·
[KalarisLabs/research-agent-skills](https://github.com/KalarisLabs/research-agent-skills)*

