---
name: scrapling
description: Undetectable, powerful web scraping and site cloning skill powered by Scrapling (https://github.com/d4vinci/Scrapling). Enables Julius to scrape JavaScript-rendered web applications (e.g. dynamic SPAs, documentation sites, portals), bypass anti-bot challenges (Cloudflare, Turnstile, bot protections) using StealthyFetcher, extract DOM structure, styles, tokens, and build production React + TypeScript clones.
compatibility: "Julius Workspace, Python 3.10+, Patchright, Playwright"
license: BSD-3-Clause
---

# Scrapling Web Scraping & UI Cloning Skill

This skill teaches Julius how to use **Scrapling** (https://github.com/d4vinci/Scrapling) for undetectable web scraping, deep DOM extraction, and building accurate React + TypeScript web clones without getting blocked by anti-bot protections.

---

## 1. Core Capabilities & Architecture

Scrapling is an undetectable, high-performance Python web scraping framework with built-in stealth browsers:

1. **`StealthyFetcher`**:
   - Uses patched headless browser engines (Patchright/Playwright) with fingerprint randomization, human-like interaction timing, and WebGL/Canvas spoofing.
   - Bypasses Cloudflare Turnstile, Cloudflare WAF, Datadome, Akamai, and perimeter bot detection.
2. **`Fetcher`**:
   - Ultra-fast HTTP client using `curl_cffi` to impersonate authentic browser TLS and HTTP/2 fingerprints.
3. **Smart Adaptability**:
   - Resilient CSS and XPath selector engine that relocates moved or dynamically rendered DOM elements automatically.
4. **Built-in CLI in Julius**:
   - `python3 -m src.scraper.scrapling_scraper <url> [--out-dir DIR] [--stealth]`

---

## 2. Python API Usage in Julius

```python
from scrapling import Fetcher, StealthyFetcher

# 1. Undetectable Stealth Scraping (for protected / JS-heavy sites)
response = StealthyFetcher.fetch("https://news.ycombinator.com", headless=True)

# 2. Extract title, HTML, and text
title = response.css("title::text").get()
html = response.html_content
all_text = response.get_all_text()

# 3. Extract links, stylesheets, and scripts
css_files = response.css('link[rel="stylesheet"]::attr(href)').getall()
js_bundles = response.css('script::attr(src)').getall()
```

---

## 3. High-Level Scraping via Julius Scraper

Julius includes a wrapper engine in `src/scraper/scrapling_scraper.py`:

```python
from src.scraper import ScraplingScraper

scraper = ScraplingScraper(out_dir="scraped_output")
page = scraper.scrape("https://example.com", stealth=True)

print("Title:", page.title)
print("Saved HTML to:", page.saved_path)
print("Found stylesheets:", len(page.css_links))
```

Or execute directly from the terminal via `run_bash`:
```bash
python3 -m src.scraper.scrapling_scraper "https://example.com" -o scraped_output
```

---

## 4. Methodology for Cloning Web Applications

When asked to clone a modern web application into TypeScript + React:

1. **Scrape Public & Shell Layouts**:
   - Run Scrapling with `StealthyFetcher` on the target URL (e.g. landing or app URLs).
   - Capture DOM hierarchies, navigation sidebars, main conversation center, model selector dropdowns, input composers, and action buttons.
2. **Extract Design Tokens**:
   - Backgrounds, surface cards, typography (font families, sizes, weights, line heights), border radii, shadows, and subtle translucent blur effects.
3. **Build the TypeScript + React Application**:
   - Place source code in the target workspace (e.g. `Julius_Web_Interface/` or a desktop project).
   - Use clean, modular components: `Sidebar`, `ConversationStream`, `MessageItem`, `Composer`, `ModelSelector`, `ArtifactPanel`.
   - Ensure strict arrow cursor standard (`cursor: default`), zero AI emoji clutter, and responsive desktop/mobile layouts.
4. **Verify & Test**:
   - Build using Vite / npm build (`npm run build`).
   - Run verification tests to guarantee zero runtime errors.
