import os
import textwrap
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path
from datetime import datetime
from core.base_agent import BaseAgent
from core.models import NewsSummary, ImageResult, SportType

ASSETS_DIR = Path(__file__).parent.parent / "assets"
OUTPUT_DIR = Path(__file__).parent.parent / "output"
OUTPUT_DIR.mkdir(exist_ok=True)

W, H = 1080, 1080

# Color palette
BG_TOP       = (10, 10, 20)
BG_BOTTOM    = (20, 30, 60)
ACCENT_GOLD  = (210, 170, 50)
ACCENT_BLUE  = (80, 145, 230)
WHITE        = (255, 255, 255)
LIGHT_GRAY   = (175, 180, 200)
CARD_FILL    = (255, 255, 255, 22)

SPORT_COLORS = {
    SportType.FOOTBALL:   (30, 160, 80),
    SportType.BASKETBALL: (220, 100, 30),
    SportType.GOLF:       (50, 160, 120),
    SportType.POKER:      (180, 40, 60),
    SportType.OTHER:      (100, 100, 180),
}

SPORT_ICONS = {
    SportType.FOOTBALL:   "FOOTBALL",
    SportType.BASKETBALL: "BASKETBALL",
    SportType.GOLF:       "GOLF",
    SportType.POKER:      "POKER",
    SportType.OTHER:      "SPORT",
}


class ImageGenAgent(BaseAgent):
    """
    Agent 3 — Image Generator
    Builds a branded 1080×1080 infographic from NewsSummary.
    """

    def __init__(self):
        super().__init__("ImageGen")

    async def execute(self, summary: NewsSummary) -> ImageResult:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"anim_sport_{ts}.jpg"
        output_path = OUTPUT_DIR / filename

        img = self._build(summary)
        img.save(str(output_path), "JPEG", quality=95)
        self.logger.info(f"Saved infographic: {output_path}")
        return ImageResult(image_path=str(output_path), success=True)

    # ── Build ─────────────────────────────────────────────────────────────────

    def _build(self, summary: NewsSummary) -> Image.Image:
        img = Image.new("RGB", (W, H))
        self._gradient(img)
        draw = ImageDraw.Draw(img, "RGBA")
        self._deco(draw)
        self._badge(draw, summary.sport_type)
        self._logo(img)
        y = self._headline(draw, summary.headline)
        y = self._divider(draw, y)
        y = self._cards(draw, summary, y)
        y = self._teams(draw, summary.teams_or_players, y)
        self._footer(draw, summary.hashtags)
        return img

    # ── Layers ────────────────────────────────────────────────────────────────

    def _gradient(self, img: Image.Image):
        draw = ImageDraw.Draw(img)
        for y in range(H):
            r = int(BG_TOP[0] + (BG_BOTTOM[0] - BG_TOP[0]) * y / H)
            g = int(BG_TOP[1] + (BG_BOTTOM[1] - BG_TOP[1]) * y / H)
            b = int(BG_TOP[2] + (BG_BOTTOM[2] - BG_TOP[2]) * y / H)
            draw.line([(0, y), (W, y)], fill=(r, g, b))

    def _deco(self, draw: ImageDraw.Draw):
        draw.rectangle([(0, 0), (W, 8)], fill=ACCENT_GOLD)
        draw.rectangle([(0, H - 8), (W, H)], fill=ACCENT_GOLD)

    def _badge(self, draw: ImageDraw.Draw, sport: SportType):
        color = SPORT_COLORS.get(sport, SPORT_COLORS[SportType.OTHER])
        label = SPORT_ICONS.get(sport, "SPORT")
        font = self._font(26, bold=True)
        draw.rounded_rectangle([(48, 44), (48 + 220, 44 + 44)], radius=22, fill=color)
        draw.text((68, 44 + 10), label, font=font, fill=WHITE)

    def _logo(self, img: Image.Image):
        logo_path = ASSETS_DIR / "logo.jpg"
        if not logo_path.exists():
            return
        logo = Image.open(logo_path).convert("RGBA")
        size = 108
        logo = logo.resize((size, size), Image.LANCZOS)
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse([(0, 0), (size, size)], fill=255)
        logo.putalpha(mask)
        img.paste(logo, (W - size - 44, 36), logo)

    def _headline(self, draw: ImageDraw.Draw, headline: str) -> int:
        font = self._font(66, bold=True)
        y = 156
        for line in textwrap.wrap(headline, width=18)[:3]:
            draw.text((60, y), line, font=font, fill=WHITE)
            y += 78
        return y

    def _divider(self, draw: ImageDraw.Draw, y: int) -> int:
        y += 14
        draw.rectangle([(60, y), (220, y + 5)], fill=ACCENT_GOLD)
        return y + 38

    def _cards(self, draw: ImageDraw.Draw, summary: NewsSummary, y: int) -> int:
        items = [
            ("WHAT", summary.what),
            ("WHERE  ·  WHEN", f"{summary.where}  ·  {summary.when}"),
            ("WHY IT MATTERS", summary.why),
        ]
        lbl_font  = self._font(24, bold=True)
        body_font = self._font(30)

        for label, content in items:
            card_h = 118
            draw.rounded_rectangle(
                [(50, y), (W - 50, y + card_h)], radius=14, fill=CARD_FILL
            )
            draw.text((78, y + 14), label, font=lbl_font, fill=ACCENT_GOLD)
            cy = y + 48
            for line in textwrap.wrap(content, width=44)[:2]:
                draw.text((78, cy), line, font=body_font, fill=WHITE)
                cy += 34
            y += card_h + 16
        return y

    def _teams(self, draw: ImageDraw.Draw, teams: list, y: int) -> int:
        if not teams:
            return y
        font = self._font(26)
        text = "  ·  ".join(str(t) for t in teams[:4])
        draw.text((60, y + 10), f"  {text}", font=font, fill=ACCENT_BLUE)
        return y + 50

    def _footer(self, draw: ImageDraw.Draw, hashtags: str):
        fy = H - 88
        draw.rectangle([(0, fy), (W, fy + 1)], fill=(255, 255, 255, 38))
        draw.text((60, fy + 16), "ANIM SPORT", font=self._font(30, bold=True), fill=ACCENT_GOLD)
        draw.text((272, fy + 20), "| ข่าวกีฬาอัพเดทรวดเร็ว", font=self._font(24), fill=LIGHT_GRAY)
        date_str = datetime.now().strftime("%d %b %Y  %H:%M")
        draw.text((W - 260, fy + 20), date_str, font=self._font(22), fill=LIGHT_GRAY)
        draw.text((60, H - 44), hashtags[:80], font=self._font(20), fill=ACCENT_BLUE)

    # ── Font ──────────────────────────────────────────────────────────────────

    def _font(self, size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
        candidates = [
            "/usr/share/fonts/truetype/noto/NotoSansThai-Bold.ttf"    if bold else "/usr/share/fonts/truetype/noto/NotoSansThai-Regular.ttf",
            "/run/current-system/sw/share/fonts/truetype/NotoSansThai-Bold.ttf" if bold else "/run/current-system/sw/share/fonts/truetype/NotoSansThai-Regular.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"        if bold else "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"    if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
        for path in candidates:
            if os.path.exists(path):
                try:
                    return ImageFont.truetype(path, size)
                except Exception:
                    continue
        return ImageFont.load_default()
