"""src.scraper.scrapling_scraper — Advanced web scraping engine powered by Scrapling.

Provides undetectable stealth scraping, DOM extraction, asset harvesting, and
offline site cloning for the Julius agent.

Usage:
    from src.scraper.scrapling_scraper import ScraplingScraper

    scraper = ScraplingScraper()
    result = scraper.scrape("https://example.com", stealth=True, save_dir="scraped_site")
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

logger = logging.getLogger(__name__)


@dataclass
class ScrapedPage:
    url: str
    status: int
    title: str
    html: str
    text: str
    markdown: str = ""
    links: list[str] = field(default_factory=list)
    css_links: list[str] = field(default_factory=list)
    js_links: list[str] = field(default_factory=list)
    image_links: list[str] = field(default_factory=list)
    saved_path: str | None = None


class ScraplingScraper:
    """High-level Scrapling orchestrator with stealth fetching and asset extraction."""

    def __init__(self, out_dir: str | Path = "scraped_data") -> None:
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def scrape(
        self,
        url: str,
        stealth: bool = True,
        save_assets: bool = True,
        save_dir: str | Path | None = None,
    ) -> ScrapedPage:
        """Fetch a single page using Scrapling (Fetcher or StealthyFetcher)."""
        target_dir = Path(save_dir) if save_dir else self.out_dir
        target_dir.mkdir(parents=True, exist_ok=True)

        try:
            from scrapling import Fetcher, StealthyFetcher
            if stealth:
                response = StealthyFetcher.fetch(url)
            else:
                response = Fetcher().get(url)
        except Exception as scrap_err:
            logger.warning("Scrapling fetch error: %s, falling back to basic scrape", scrap_err)
            return self._fallback_scrape(url, target_dir)

        status = getattr(response, "status", 200)
        html = getattr(response, "html_content", None) or (response.body.decode("utf-8", errors="replace") if hasattr(response, "body") else "")
        title_el = response.css("title::text").get() if hasattr(response, "css") else ""
        title = title_el.strip() if title_el else ""
        text = response.get_all_text() if hasattr(response, "get_all_text") else ""
        markdown = getattr(response, "markdown", "") or ""

        # Extract links
        links = []
        css_links = []
        js_links = []
        image_links = []

        if hasattr(response, "css"):
            for a in response.css("a::attr(href)").getall():
                if a and not a.startswith(("#", "javascript:", "mailto:")):
                    links.append(urljoin(url, a))
            for c in response.css('link[rel="stylesheet"]::attr(href)').getall():
                if c:
                    css_links.append(urljoin(url, c))
            for s in response.css("script::attr(src)").getall():
                if s:
                    js_links.append(urljoin(url, s))
            for img in response.css("img::attr(src)").getall():
                if img:
                    image_links.append(urljoin(url, img))

        # Save HTML and summary to disk
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        parsed = urlparse(url)
        clean_host = re.sub(r"[^\w\-.]", "_", parsed.netloc or "page")
        page_file = target_dir / f"{clean_host}_{stamp}.html"
        page_file.write_text(html, encoding="utf-8")

        summary_file = target_dir / f"{clean_host}_{stamp}_summary.json"
        summary_data = {
            "url": url,
            "status": status,
            "title": title,
            "html_file": str(page_file),
            "links_count": len(links),
            "css_links_count": len(css_links),
            "js_links_count": len(js_links),
            "image_links_count": len(image_links),
            "css_links": css_links[:20],
            "js_links": js_links[:20],
            "sample_links": links[:30],
        }
        summary_file.write_text(json.dumps(summary_data, indent=2), encoding="utf-8")

        return ScrapedPage(
            url=url,
            status=status,
            title=title,
            html=html,
            text=text,
            markdown=markdown,
            links=links,
            css_links=css_links,
            js_links=js_links,
            image_links=image_links,
            saved_path=str(page_file),
        )

    def _fallback_scrape(self, url: str, target_dir: Path) -> ScrapedPage:
        import urllib.request
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            html = resp.read().decode("utf-8", errors="replace")
            status = resp.status
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        page_file = target_dir / f"fallback_{stamp}.html"
        page_file.write_text(html, encoding="utf-8")
        return ScrapedPage(
            url=url,
            status=status,
            title="",
            html=html,
            text="",
            saved_path=str(page_file),
        )


def main():
    parser = argparse.ArgumentParser(description="Scrapling web scraping CLI for Julius")
    parser.add_argument("url", help="Target URL to scrape")
    parser.add_argument("--out-dir", "-o", default="scraped_output", help="Output directory")
    parser.add_argument("--stealth", action="store_true", default=True, help="Use stealth anti-bot fetcher")
    parser.add_argument("--no-stealth", dest="stealth", action="store_false", help="Use standard fetcher")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    scraper = ScraplingScraper(out_dir=args.out_dir)
    res = scraper.scrape(args.url, stealth=args.stealth)
    print(f"Scraped {res.url} (status {res.status})")
    print(f"Title: {res.title}")
    print(f"HTML saved to: {res.saved_path}")
    print(f"Discovered: {len(res.links)} links, {len(res.css_links)} stylesheets, {len(res.js_links)} scripts")


if __name__ == "__main__":
    main()
