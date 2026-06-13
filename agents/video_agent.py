import asyncio
import os
import re
import subprocess
import textwrap
import logging
from pathlib import Path
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont
import numpy as np

from core.base_agent import BaseAgent
from core.models import NewsSummary, RawInput, VideoResult, AgentStatus

VIDEO_W, VIDEO_H = 1080, 1920  # 9:16 portrait for YouTube Shorts / Instagram Reels
FPS = 24

FONT_PATHS = [
    "/usr/share/fonts/truetype/noto/NotoSansThai-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "C:/Windows/Fonts/tahoma.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
]


class VideoAgent(BaseAgent):
    """
    Agent 3b — Video Creator (runs parallel with ImageGen + FactChecker)

    Produces a 9:16 portrait MP4 (1080×1920) containing:
    - Pexels news image as background
    - Thai AI voiceover via Google Cloud Neural2 TTS (gTTS fallback)
    - Subtitles burned in via FFmpeg (PIL fallback if FFmpeg unavailable)
    - Anim Sport logo watermark
    """

    def __init__(self):
        super().__init__("VideoAgent")
        self.output_dir = Path("output")
        self.output_dir.mkdir(exist_ok=True)
        self.logo_path = Path("assets/logo.jpg")

    async def execute(self, summary: NewsSummary, raw_input: RawInput = None) -> VideoResult:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        audio_file  = f"audio_{ts}.mp3"
        nosub_file  = f"nosub_{ts}.mp4"
        srt_file    = f"subs_{ts}.srt"
        video_file  = f"video_{ts}.mp4"

        audio_path  = str(self.output_dir / audio_file)
        nosub_path  = str(self.output_dir / nosub_file)
        srt_path    = str(self.output_dir / srt_file)
        video_path  = str(self.output_dir / video_file)

        try:
            script = self._build_script(summary)
            has_audio = await self._generate_tts(script, audio_path)

            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                self._render,
                summary, raw_input, script,
                audio_path, nosub_path, srt_path, video_path,
                nosub_file, srt_file, video_file,
                has_audio,
            )

            return VideoResult(video_path=video_path, status=AgentStatus.SUCCESS)

        except Exception as e:
            self.logger.error(f"VideoAgent failed: {e}")
            return VideoResult(status=AgentStatus.FAILED, error=str(e))
        finally:
            for p in [audio_path, nosub_path, srt_path]:
                try:
                    os.remove(p)
                except OSError:
                    pass

    # ── Script builder ────────────────────────────────────────────────────────

    def _build_script(self, summary: NewsSummary) -> str:
        parts = [summary.headline]
        for text in [summary.what, summary.where, summary.when, summary.why]:
            if text and text.strip():
                parts.append(text.strip())
        return " ".join(parts)

    # ── TTS ───────────────────────────────────────────────────────────────────

    async def _generate_tts(self, script: str, audio_path: str) -> bool:
        loop = asyncio.get_event_loop()

        # Primary: Google Cloud Neural2 Thai TTS
        api_key = os.getenv("GOOGLE_TTS_API_KEY", "")
        if api_key:
            ok = await loop.run_in_executor(None, self._google_tts, script, audio_path, api_key)
            if ok:
                return True
            self.logger.warning("Google TTS failed — falling back to gTTS")

        # Fallback: gTTS (free, lower quality)
        try:
            from gtts import gTTS
            await loop.run_in_executor(
                None,
                lambda: gTTS(text=script, lang="th", slow=False).save(audio_path),
            )
            self.logger.info(f"gTTS saved: {audio_path}")
            return True
        except Exception as e:
            self.logger.warning(f"TTS failed (silent video): {e}")
            return False

    def _google_tts(self, script: str, audio_path: str, api_key: str) -> bool:
        import base64
        import requests as req

        try:
            resp = req.post(
                f"https://texttospeech.googleapis.com/v1/text:synthesize?key={api_key}",
                json={
                    "input": {"text": script},
                    "voice": {"languageCode": "th-TH", "name": "th-TH-Neural2-C"},
                    "audioConfig": {"audioEncoding": "MP3", "speakingRate": 1.0},
                },
                timeout=30,
            )
            data = resp.json()
            if "audioContent" not in data:
                err = data.get("error", {}).get("message", str(data)[:200])
                self.logger.warning(f"Google TTS API error: {err}")
                return False
            audio_bytes = base64.b64decode(data["audioContent"])
            with open(audio_path, "wb") as f:
                f.write(audio_bytes)
            self.logger.info(f"Google Neural2 TTS saved ({len(audio_bytes)//1024} KB): {audio_path}")
            return True
        except Exception as e:
            self.logger.warning(f"Google TTS exception: {e}")
            return False

    # ── Main render ───────────────────────────────────────────────────────────

    def _render(
        self,
        summary: NewsSummary,
        raw_input: RawInput,
        script: str,
        audio_path: str,
        nosub_path: str,
        srt_path: str,
        video_path: str,
        nosub_file: str,
        srt_file: str,
        video_file: str,
        has_audio: bool,
    ) -> None:
        from moviepy import ImageClip, AudioFileClip

        # Build static portrait frame (no subtitle text — FFmpeg handles that)
        news_img   = self._load_image(raw_input)
        base_frame = self._build_portrait_frame(news_img, summary)

        # Determine duration from audio
        if has_audio and os.path.exists(audio_path):
            audio    = AudioFileClip(audio_path)
            duration = float(min(max(audio.duration, 15.0), 180.0))
        else:
            audio    = None
            duration = 30.0

        # Write video without subtitles
        clip = ImageClip(np.array(base_frame), duration=duration)
        if audio:
            clip = clip.with_audio(audio.subclipped(0, duration))

        clip.write_videofile(
            nosub_path, fps=FPS, codec="libx264", audio_codec="aac",
            logger=None,
        )
        if audio:
            audio.close()
        clip.close()

        # Generate SRT subtitle file
        chunks = self._split_chunks(script)
        with open(srt_path, "w", encoding="utf-8") as f:
            f.write(self._build_srt(chunks, duration))

        # Burn subtitles with FFmpeg; fall back to no-subtitle video if unavailable
        burned = self._ffmpeg_burn(nosub_file, srt_file, video_file)
        if not burned:
            self.logger.warning("FFmpeg subtitles unavailable — using video without subtitles")
            import shutil
            shutil.copy2(nosub_path, video_path)

    # ── Frame builders ────────────────────────────────────────────────────────

    def _load_image(self, raw_input: RawInput) -> Image.Image:
        if raw_input and raw_input.image_path and os.path.exists(raw_input.image_path):
            return Image.open(raw_input.image_path).convert("RGB")
        return Image.new("RGB", (1080, 1080), (20, 30, 60))

    def _build_portrait_frame(self, news_img: Image.Image, summary: NewsSummary) -> Image.Image:
        frame = Image.new("RGB", (VIDEO_W, VIDEO_H), (10, 15, 30))

        # Top 55%: Pexels photo
        img_h = int(VIDEO_H * 0.55)
        frame.paste(news_img.resize((VIDEO_W, img_h), Image.LANCZOS), (0, 0))

        # Gradient fade photo → dark panel
        gradient = Image.new("RGBA", (VIDEO_W, 120), (0, 0, 0, 0))
        gd = ImageDraw.Draw(gradient)
        for y in range(120):
            gd.line([(0, y), (VIDEO_W, y)], fill=(10, 15, 30, int(y / 120 * 240)))
        frame_rgba = frame.convert("RGBA")
        frame_rgba.paste(gradient, (0, img_h - 40), gradient)
        frame = frame_rgba.convert("RGB")

        # Headline + body text
        draw   = ImageDraw.Draw(frame)
        h_font, b_font = self._load_fonts(50, 34)
        y = int(VIDEO_H * 0.58)

        for line in textwrap.wrap(summary.headline, width=26)[:3]:
            draw.text((40, y), line, font=h_font, fill=(255, 220, 50))
            y += 60

        y += 10
        for field_text in [summary.what, summary.where]:
            if field_text and field_text.strip():
                for line in textwrap.wrap(field_text, width=40)[:2]:
                    draw.text((40, y), line, font=b_font, fill=(200, 200, 215))
                    y += 42
                y += 6

        return self._paste_logo(frame)

    def _paste_logo(self, frame: Image.Image) -> Image.Image:
        if not self.logo_path.exists():
            return frame
        logo = Image.open(self.logo_path).convert("RGBA")
        size = 110
        logo = logo.resize((size, size), Image.LANCZOS)
        r, g, b, a = logo.split()
        logo.putalpha(a.point(lambda v: int(v * 0.75)))

        x = VIDEO_W - size - 24
        y = int(VIDEO_H * 0.83) - size
        base = frame.convert("RGBA")
        base.paste(logo, (x, y), logo)
        return base.convert("RGB")

    # ── SRT generation ────────────────────────────────────────────────────────

    def _build_srt(self, chunks: list[str], total_dur: float) -> str:
        lines = []
        chunk_dur = total_dur / max(len(chunks), 1)
        for i, chunk in enumerate(chunks):
            start = i * chunk_dur
            end   = start + chunk_dur
            lines += [
                str(i + 1),
                f"{self._srt_time(start)} --> {self._srt_time(end)}",
                chunk,
                "",
            ]
        return "\n".join(lines)

    @staticmethod
    def _srt_time(seconds: float) -> str:
        h  = int(seconds // 3600)
        m  = int((seconds % 3600) // 60)
        s  = int(seconds % 60)
        ms = int((seconds % 1) * 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    # ── FFmpeg subtitle burn ───────────────────────────────────────────────────

    def _ffmpeg_burn(self, nosub_file: str, srt_file: str, out_file: str) -> bool:
        """
        Runs FFmpeg with the subtitles filter.
        All three filenames are relative to self.output_dir to avoid
        path-escaping issues across platforms.
        """
        style = (
            "FontSize=20,"
            "PrimaryColour=&H00FFFFFF,"
            "OutlineColour=&H00000000,"
            "Outline=2,"
            "Alignment=2"
        )
        try:
            result = subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-i", nosub_file,
                    "-vf", f"subtitles={srt_file}:force_style='{style}'",
                    "-c:a", "copy",
                    out_file,
                ],
                cwd=str(self.output_dir),
                capture_output=True,
                text=True,
                timeout=300,
            )
            if result.returncode != 0:
                self.logger.warning(f"FFmpeg stderr: {result.stderr[-300:]}")
            return result.returncode == 0
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            self.logger.warning(f"FFmpeg not available: {e}")
            return False

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _load_fonts(self, h_size: int, b_size: int):
        fonts = []
        for size in [h_size, b_size]:
            font = None
            for path in FONT_PATHS:
                if os.path.exists(path):
                    try:
                        font = ImageFont.truetype(path, size)
                        break
                    except Exception:
                        continue
            fonts.append(font or ImageFont.load_default())
        return tuple(fonts)

    def _split_chunks(self, text: str) -> list[str]:
        parts  = re.split(r'(?<=[.!?।])\s+', text.strip())
        chunks = [p.strip() for p in parts if p.strip()]
        if len(chunks) <= 1 and chunks:
            words  = chunks[0].split()
            chunks = [" ".join(words[i:i + 8]) for i in range(0, len(words), 8)]
        return chunks or [text]
