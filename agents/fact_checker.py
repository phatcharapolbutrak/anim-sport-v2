import os
import re
import json
import anthropic
from core.base_agent import BaseAgent
from core.models import NewsSummary, FactCheckResult

SYSTEM_PROMPT = """คุณคือผู้ตรวจสอบข้อเท็จจริงด้านกีฬาของ Anim Sport

ตรวจสอบสรุปข่าวกีฬาในด้านเหล่านี้:
1. คำสะกดผิด (ชื่อทีม นักกีฬา เมือง)
2. ตัวเลขสกอร์ที่ผิดปกติ (เช่น 50-0 ในฟุตบอล)
3. ชื่อทีม/ผู้เล่นที่เขียนผิด
4. ข้อมูลที่ขัดแย้งกันในตัวเอง

ตอบกลับด้วย JSON เท่านั้น:
{
  "passed": true หรือ false,
  "score": คะแนน 0-100,
  "issues": ["ปัญหาที่พบ..."],
  "corrections": {
    "headline": "แก้ไขถ้าจำเป็น หรือ null",
    "what": "แก้ไขถ้าจำเป็น หรือ null",
    "caption": "แก้ไขถ้าจำเป็น หรือ null"
  }
}

ถ้าไม่พบปัญหา: passed=true, score=100, issues=[], corrections ทุกฟิลด์เป็น null"""

PASS_THRESHOLD = 60  # minimum score to proceed


class FactCheckerAgent(BaseAgent):
    """
    Agent 4 — Fact Checker

    Uses Claude to verify:
    - Spelling of team/player names
    - Score plausibility
    - Internal consistency

    Returns FactCheckResult with corrected summary if issues found.
    """

    def __init__(self):
        super().__init__("FactChecker")
        self.client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

    async def execute(self, summary: NewsSummary) -> FactCheckResult:
        payload = {
            "headline": summary.headline,
            "what": summary.what,
            "where": summary.where,
            "when": summary.when,
            "why": summary.why,
            "caption": summary.caption,
            "sport_type": summary.sport_type.value,
            "teams_or_players": summary.teams_or_players,
        }

        response = self.client.messages.create(
            model="claude-opus-4-5",
            max_tokens=512,
            system=SYSTEM_PROMPT,
            messages=[{
                "role": "user",
                "content": f"ตรวจสอบข้อมูลนี้:\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
            }],
        )

        data = self._parse(response.content[0].text)
        result = FactCheckResult(
            passed=data.get("passed", True),
            score=data.get("score", 100),
            issues=data.get("issues", []),
        )

        # Apply corrections to summary if any
        corrections = data.get("corrections", {})
        if any(v for v in corrections.values() if v):
            corrected = NewsSummary(
                headline=corrections.get("headline") or summary.headline,
                what=corrections.get("what") or summary.what,
                where=summary.where,
                when=summary.when,
                why=summary.why,
                caption=corrections.get("caption") or summary.caption,
                hashtags=summary.hashtags,
                sport_type=summary.sport_type,
                teams_or_players=summary.teams_or_players,
            )
            result.corrected_summary = corrected
            self.logger.info(f"Applied {len([v for v in corrections.values() if v])} corrections")

        if result.issues:
            self.logger.info(f"Issues found: {result.issues}")
        else:
            self.logger.info(f"Fact check passed (score: {result.score})")

        # Force pass if score above threshold even with minor issues
        if result.score >= PASS_THRESHOLD:
            result.passed = True

        return result

    def _parse(self, text: str) -> dict:
        text = re.sub(r"```json\s*|\s*```", "", text).strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            self.logger.warning("Fact check JSON parse failed — assuming passed")
            return {"passed": True, "score": 80, "issues": [], "corrections": {}}
