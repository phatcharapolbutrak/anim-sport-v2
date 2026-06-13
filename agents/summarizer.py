import os
import re
import json
import base64
import anthropic
from pathlib import Path
from core.base_agent import BaseAgent
from core.models import RawInput, NewsSummary, SportType

SYSTEM_PROMPT = """คุณคือ AI บรรณาธิการกีฬาของ Anim Sport ผู้เชี่ยวชาญด้านฟุตบอลโลก FIFA 2026

งานของคุณคือสรุปข่าว FIFA World Cup 2026 ให้กระชับ เข้าใจง่าย สำหรับแฟนบอลชาวไทย

กฎสำคัญ:
- สรุปเฉพาะข่าวที่เกี่ยวข้องกับ FIFA World Cup 2026 เท่านั้น
- what, where, when, why รวมกันต้องไม่เกิน 8 บรรทัด
- ใช้ภาษาไทยที่อ่านง่าย กระตุ้นความสนใจ

ตอบกลับด้วย JSON เท่านั้น ห้ามมีข้อความอื่น ห้ามมี markdown:

{
  "headline": "หัวข้อข่าวสั้นๆ ไม่เกิน 10 คำ ภาษาไทย",
  "what": "เกิดอะไรขึ้น — สรุปสั้นๆ 1-2 ประโยค (ฟุตบอลโลก 2026)",
  "where": "สถานที่จัดแข่ง (เมือง/สนาม/ประเทศ)",
  "when": "วันและเวลาแข่งขัน หรือวันที่เกิดเหตุการณ์",
  "why": "ทำไมถึงสำคัญ — ผลกระทบต่อตาราง/รอบ/ทีม 1-2 ประโยค",
  "caption": "ข้อความโพส Facebook hook ดึงดูด 1-2 ประโยค + emoji ภาษาไทย",
  "hashtags": "#AnimSport #WorldCup2026 #FIFA2026 และ hashtag ที่เกี่ยวข้อง 4-6 อัน",
  "sport_type": "football",
  "teams_or_players": ["ชื่อทีม/ผู้เล่นสำคัญ ไม่เกิน 4 รายการ"]
}"""


class SummarizerAgent(BaseAgent):
    """
    Agent 2 — Summarizer
    
    Accepts text or image (screenshot) via RawInput.
    Returns structured NewsSummary.
    """

    def __init__(self):
        super().__init__("Summarizer")
        self.client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

    async def execute(self, raw_input: RawInput) -> NewsSummary:
        # Prefer text: image_path is a Pexels stock photo, not the news article itself
        if raw_input.text:
            self.logger.info("Summarizing from text")
            data = self._call_text(raw_input.text)
        elif raw_input.image_path:
            self.logger.info("Summarizing from image (Claude Vision)")
            data = self._call_vision(raw_input.image_path)
        else:
            raise ValueError("RawInput ต้องมี text หรือ image_path")

        return self._to_summary(data)

    # ── Claude calls ──────────────────────────────────────────────────────────

    def _call_text(self, text: str) -> dict:
        response = self.client.messages.create(
            model="claude-opus-4-5",
            max_tokens=1024,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": f"สรุปข่าว FIFA World Cup 2026 นี้:\n\n{text}"}],
        )
        return self._parse(response.content[0].text)

    def _call_vision(self, image_path: str) -> dict:
        with open(image_path, "rb") as f:
            img_b64 = base64.standard_b64encode(f.read()).decode()

        ext = Path(image_path).suffix.lower()
        media_map = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                     ".png": "image/png", ".webp": "image/webp"}
        media_type = media_map.get(ext, "image/jpeg")

        response = self.client.messages.create(
            model="claude-opus-4-5",
            max_tokens=1024,
            system=SYSTEM_PROMPT,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image", "source": {
                        "type": "base64", "media_type": media_type, "data": img_b64
                    }},
                    {"type": "text", "text": "อ่านภาพนี้และสรุปข่าวกีฬา"}
                ]
            }],
        )
        return self._parse(response.content[0].text)

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _parse(self, text: str) -> dict:
        text = re.sub(r"```json\s*|\s*```", "", text).strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            self.logger.warning("JSON parse failed — using fallback")
            return {
                "headline": "ข่าวกีฬาล่าสุด",
                "what": text[:200],
                "where": "-", "when": "-", "why": "-",
                "caption": text[:100],
                "hashtags": "#AnimSport #กีฬา",
                "sport_type": "other",
                "teams_or_players": [],
            }

    def _to_summary(self, data: dict) -> NewsSummary:
        sport_map = {s.value: s for s in SportType}
        sport = sport_map.get(data.get("sport_type", "other"), SportType.OTHER)
        return NewsSummary(
            headline=data.get("headline", ""),
            what=data.get("what", ""),
            where=data.get("where", ""),
            when=data.get("when", ""),
            why=data.get("why", ""),
            caption=data.get("caption", ""),
            hashtags=data.get("hashtags", "#AnimSport"),
            sport_type=sport,
            teams_or_players=data.get("teams_or_players", []),
        )
