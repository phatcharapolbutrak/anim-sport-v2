import asyncio
import json
import re
import ssl
import textwrap
import os
from html.parser import HTMLParser
from pathlib import Path
from datetime import datetime

import aiohttp
import certifi
import feedparser
from PIL import Image, ImageDraw, ImageFont

from core.base_agent import BaseAgent
from core.models import RawInput

OUTPUT_DIR  = Path("output")
ASSETS_DIR  = Path("assets")
LOGO_PATH   = ASSETS_DIR / "logo.jpg"

RSS_FEEDS = {
    "football": [
        "https://www.espn.com/espn/rss/soccer/news",
        "https://feeds.bbci.co.uk/sport/football/rss.xml",
    ],
}

# Keywords that qualify an article as World Cup 2026 related
WORLDCUP_KEYWORDS = [
    "world cup", "fifa", "2026", "worldcup", "qatar",
    "group stage", "knockout", "match result",
    "บอลโลก", "ฟุตบอลโลก", "ฟีฟ่า",
]

PRIORITY_KEYWORDS = WORLDCUP_KEYWORDS

POSTED_URLS_FILE = Path("data/posted_urls.json")

SPORT_LABELS = {
    "football":   "FOOTBALL",
    "basketball": "BASKETBALL",
    "golf":       "GOLF",
    "tennis":     "TENNIS",
}

SPORT_ICONS = {
    "football":   "⚽",
    "basketball": "🏀",
    "golf":       "⛳",
    "tennis":     "🎾",
}

# Reject images smaller than this (icons, 1×1 trackers, thumbnails)
MIN_IMAGE_BYTES = 20_000

# Browser-like headers to avoid 202/403 bot challenges
SCRAPE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept":          "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}

FONT_PATHS = [
    "/usr/share/fonts/truetype/noto/NotoSansThai-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/tahomabd.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
]


# ── HTML parsers ──────────────────────────────────────────────────────────────

class _HeadMetaParser(HTMLParser):
    """Extracts og:image / twitter:image from <head> meta tags."""

    def __init__(self):
        super().__init__()
        self.image_url = ""
        self._past_head = False

    def handle_starttag(self, tag: str, attrs):
        if self._past_head:
            return
        if tag in ("body", "main", "article", "section"):
            self._past_head = True
            return
        if tag != "meta":
            return
        d = dict(attrs)
        prop = d.get("property", "") or d.get("name", "")
        if prop in ("og:image", "og:image:secure_url", "twitter:image"):
            url = d.get("content", "").strip()
            if url and not self.image_url:
                self.image_url = url


class _BodyImgParser(HTMLParser):
    """Finds the first plausible content <img> with an absolute src."""

    _IMG_EXTS = re.compile(r'\.(jpe?g|png|webp)(\?.*)?$', re.IGNORECASE)
    _SKIP = ("pixel", "icon", "logo", "avatar", "1x1", "spacer", "ad", "badge", "sprite")

    def __init__(self):
        super().__init__()
        self.image_url = ""

    def handle_starttag(self, tag: str, attrs):
        if self.image_url or tag != "img":
            return
        d = dict(attrs)
        src = d.get("src", "").strip()
        if src.startswith("http") and self._IMG_EXTS.search(src):
            if not any(skip in src.lower() for skip in self._SKIP):
                self.image_url = src


# ── Agent ─────────────────────────────────────────────────────────────────────

class NewsFetcherAgent(BaseAgent):
    """
    Agent 1 — News Fetcher

    Image resolution order for each article:
      1. RSS feed embedded media  (media:thumbnail / media:content / enclosures)
      2. Article page og:image / twitter:image  (scrapes source URL)
      3. First plausible <img> in the article body
      4. Dark branded Anim Sport card  (PIL-generated, no network needed)
    """

    def __init__(self):
        super().__init__("NewsFetcher")
        self._ssl = ssl.create_default_context(cafile=certifi.where())
        OUTPUT_DIR.mkdir(exist_ok=True)
        POSTED_URLS_FILE.parent.mkdir(exist_ok=True)

    def _session(self) -> aiohttp.ClientSession:
        return aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(ssl=self._ssl),
            headers=SCRAPE_HEADERS,
        )

    # ── Main execute ──────────────────────────────────────────────────────────

    async def execute(self, sport: str = "football") -> RawInput:
        self.logger.info(f"Fetching {sport} RSS feeds (World Cup 2026 filter)")
        article = await self._fetch_rss(sport)
        image_path = await self._resolve_image(article, sport)
        self._mark_posted(article["link"])

        return RawInput(
            text=f"{article['title']}\n\n{article['summary']}",
            image_path=image_path,
            image_url="",
            source="rss",
            article_url=article["link"],
        )

    # ── Duplicate tracking ────────────────────────────────────────────────────

    def _load_posted_urls(self) -> set:
        try:
            if POSTED_URLS_FILE.exists():
                return set(json.loads(POSTED_URLS_FILE.read_text(encoding="utf-8")))
        except Exception as e:
            self.logger.warning(f"Could not load posted URLs: {e}")
        return set()

    def _mark_posted(self, url: str) -> None:
        if not url:
            return
        try:
            urls = self._load_posted_urls()
            urls.add(url)
            # Keep last 500 URLs to cap file size
            trimmed = list(urls)[-500:]
            POSTED_URLS_FILE.write_text(
                json.dumps(trimmed, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            self.logger.warning(f"Could not save posted URL: {e}")

    # ── RSS ───────────────────────────────────────────────────────────────────

    async def _fetch_rss(self, sport: str) -> dict:
        feeds = RSS_FEEDS.get(sport, RSS_FEEDS["football"])
        loop  = asyncio.get_event_loop()

        parsed = await asyncio.gather(
            *[loop.run_in_executor(None, feedparser.parse, url) for url in feeds],
            return_exceptions=True,
        )

        posted_urls = self._load_posted_urls()
        articles = []
        for url, result in zip(feeds, parsed):
            if isinstance(result, Exception):
                self.logger.warning(f"RSS failed {url}: {result}")
                continue
            for entry in result.entries[:20]:
                title   = entry.get("title", "")
                summary = entry.get("summary", "")
                link    = entry.get("link", "")

                # Skip already-posted articles
                if link and link in posted_urls:
                    self.logger.debug(f"Skipping duplicate: {title[:60]}")
                    continue

                score = self._score(title + " " + summary)
                # Must match at least one World Cup keyword
                if score == 0:
                    continue

                articles.append({
                    "title":    title,
                    "summary":  summary,
                    "link":     link,
                    "rss_img":  self._rss_image(entry),
                    "priority": score,
                })

        if not articles:
            raise ValueError(
                "ไม่พบข่าว World Cup 2026 ใหม่จาก RSS feeds — ข่าวซ้ำหรือไม่มีในฟีด"
            )

        articles.sort(key=lambda a: a["priority"], reverse=True)
        top = articles[0]
        self.logger.info(f"Top WC2026 article [{top['priority']}]: {top['title'][:80]}")
        return top

    def _rss_image(self, entry) -> str:
        """Extract the best image URL embedded directly in an RSS entry."""
        for thumb in getattr(entry, "media_thumbnail", []):
            url = thumb.get("url", "")
            if url:
                return url
        for mc in getattr(entry, "media_content", []):
            url  = mc.get("url", "")
            kind = mc.get("medium", "") or mc.get("type", "")
            if url and "image" in kind:
                return url
        for enc in getattr(entry, "enclosures", []):
            url  = enc.get("href", "") or enc.get("url", "")
            kind = enc.get("type", "")
            if url and kind.startswith("image"):
                return url
        return ""

    def _score(self, text: str) -> int:
        t = text.lower()
        return sum(1 for kw in PRIORITY_KEYWORDS if kw in t)

    # ── Image resolution ──────────────────────────────────────────────────────

    async def _resolve_image(self, article: dict, sport: str) -> str:
        """
        Try (1) RSS media → (2) article page scrape → (3) branded card.
        Returns a local file path in every case.
        """

        # Layer 1 — image embedded in RSS feed
        if article.get("rss_img"):
            self.logger.info(f"Layer 1 — RSS media: {article['rss_img'][:80]}")
            path = await self._download_image(article["rss_img"], "rss")
            if path:
                return path
            self.logger.warning("RSS image too small or failed — trying article page")

        # Layer 2 — scrape the actual article page
        if article.get("link"):
            img_url = await self._scrape_article_image(article["link"])
            if img_url:
                self.logger.info(f"Layer 2 — Article page: {img_url[:80]}")
                path = await self._download_image(img_url, "article")
                if path:
                    return path
                self.logger.warning("Article image download failed — using branded card")
        else:
            self.logger.info("No article link — skipping page scrape")

        # Layer 3 — PIL branded card (always succeeds)
        self.logger.info("Layer 3 — Branded card fallback")
        return self._make_branded_card(sport, article["title"])

    # ── Article page scraper ──────────────────────────────────────────────────

    async def _scrape_article_image(self, url: str) -> str:
        """Fetch article HTML, parse og:image then first <img>. Returns URL or ''."""
        try:
            async with self._session() as session:
                async with session.get(
                    url,
                    timeout=aiohttp.ClientTimeout(total=12),
                    allow_redirects=True,
                ) as resp:
                    if resp.status != 200:
                        self.logger.warning(f"Article page {resp.status}: {url[:70]}")
                        return ""
                    # 128 KB is enough to capture <head> and the first few body elements
                    html = (await resp.content.read(131_072)).decode("utf-8", errors="ignore")

            head_p = _HeadMetaParser()
            head_p.feed(html)
            if head_p.image_url:
                return head_p.image_url

            body_p = _BodyImgParser()
            body_p.feed(html)
            return body_p.image_url

        except Exception as e:
            self.logger.warning(f"Article scrape failed ({url[:60]}): {e}")
            return ""

    # ── Image downloader ──────────────────────────────────────────────────────

    async def _download_image(self, url: str, label: str) -> str:
        """Download image to output/. Returns local path or '' if too small / failed."""
        try:
            async with self._session() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                    if resp.status != 200:
                        return ""
                    content_type = resp.headers.get("Content-Type", "")
                    data = await resp.read()

            if len(data) < MIN_IMAGE_BYTES:
                self.logger.warning(f"Image too small ({len(data)} B): {url[:60]}")
                return ""

            ts   = datetime.now().strftime("%Y%m%d_%H%M%S")
            ext  = self._guess_ext(url, content_type)
            path = str(OUTPUT_DIR / f"{label}_{ts}{ext}")
            with open(path, "wb") as f:
                f.write(data)
            self.logger.info(f"Downloaded {label} image ({len(data)//1024} KB): {path}")
            return path

        except Exception as e:
            self.logger.warning(f"Image download failed: {e}")
            return ""

    @staticmethod
    def _guess_ext(url: str, content_type: str) -> str:
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            if ext in url.lower():
                return ".jpg" if ext == ".jpeg" else ext
        if "png"  in content_type: return ".png"
        if "webp" in content_type: return ".webp"
        return ".jpg"

    # ── Branded card (PIL fallback) ───────────────────────────────────────────

    def _make_branded_card(self, sport: str, headline: str) -> str:
        """
        Generate a 1200×675 dark branded card when no real article image is available.
        Always returns a valid local path.
        """
        W, H = 1200, 675

        # ── Background gradient (dark navy) ───────────────────────────────────
        img  = Image.new("RGB", (W, H), (8, 12, 28))
        draw = ImageDraw.Draw(img)

        # Vertical gradient: slightly lighter at top
        for y in range(H):
            t = y / H
            r = int(8  + (18 - 8)  * (1 - t))
            g = int(12 + (25 - 12) * (1 - t))
            b = int(28 + (55 - 28) * (1 - t))
            draw.line([(0, y), (W, y)], fill=(r, g, b))

        # Subtle diagonal grid lines
        GRID = (255, 255, 255, 12)
        grid_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gd = ImageDraw.Draw(grid_img)
        step = 80
        for x in range(-H, W + H, step):
            gd.line([(x, 0), (x + H, H)], fill=GRID, width=1)
        img = Image.alpha_composite(img.convert("RGBA"), grid_img).convert("RGB")
        draw = ImageDraw.Draw(img)

        # ── Gold accent bars ──────────────────────────────────────────────────
        GOLD = (255, 180, 0)
        draw.rectangle([(0, 0),      (W, 5)],    fill=GOLD)
        draw.rectangle([(0, H - 5),  (W, H)],    fill=GOLD)

        # ── Logo ──────────────────────────────────────────────────────────────
        logo_x = 80
        if LOGO_PATH.exists():
            try:
                logo = Image.open(LOGO_PATH).convert("RGBA")
                logo_h = 130
                ratio  = logo_h / logo.height
                logo_w = int(logo.width * ratio)
                logo   = logo.resize((logo_w, logo_h), Image.LANCZOS)
                # Fade alpha slightly
                r, g, b, a = logo.split()
                logo.putalpha(a.point(lambda v: int(v * 0.92)))
                logo_y = (H - logo_h) // 2
                img.paste(logo, (logo_x, logo_y), logo)
                logo_x += logo_w + 60
            except Exception:
                pass

        # ── Fonts ─────────────────────────────────────────────────────────────
        f_brand  = self._load_font(72)
        f_label  = self._load_font(32)
        f_sub    = self._load_font(26)

        # ── "ANIM SPORT" brand text ───────────────────────────────────────────
        brand_text = "ANIM SPORT"
        bw, bh = self._text_size(draw, brand_text, f_brand)
        brand_y = H // 2 - bh - 20
        draw.text((logo_x, brand_y), brand_text, font=f_brand, fill=(255, 255, 255))

        # ── Gold underline under brand ────────────────────────────────────────
        line_y = brand_y + bh + 10
        draw.rectangle([(logo_x, line_y), (logo_x + bw, line_y + 3)], fill=GOLD)

        # ── Sport label ───────────────────────────────────────────────────────
        icon  = SPORT_ICONS.get(sport, "🏆")
        label = f"{icon}  {SPORT_LABELS.get(sport, sport.upper())}"
        draw.text((logo_x, line_y + 16), label, font=f_label, fill=GOLD)

        # ── Headline (truncated, grey) ────────────────────────────────────────
        safe_headline = headline.encode("ascii", "ignore").decode()  # strip non-ASCII for fallback font
        wrapped = textwrap.fill(safe_headline or headline, width=42)[:120]
        draw.text((logo_x, line_y + 70), wrapped, font=f_sub, fill=(160, 168, 185))

        # ── Save ──────────────────────────────────────────────────────────────
        ts   = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = str(OUTPUT_DIR / f"branded_{ts}.jpg")
        img.save(path, "JPEG", quality=92)
        self.logger.info(f"Branded card generated: {path}")
        return path

    def _load_font(self, size: int) -> ImageFont.FreeTypeFont:
        for fp in FONT_PATHS:
            if os.path.exists(fp):
                try:
                    return ImageFont.truetype(fp, size)
                except Exception:
                    continue
        return ImageFont.load_default()

    @staticmethod
    def _text_size(draw: ImageDraw.ImageDraw, text: str, font) -> tuple[int, int]:
        bb = draw.textbbox((0, 0), text, font=font)
        return bb[2] - bb[0], bb[3] - bb[1]
