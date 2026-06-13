import asyncio
import logging

from core.models import PipelineResult, FactCheckResult, VideoResult, AgentStatus
from agents.news_fetcher import NewsFetcherAgent
from agents.summarizer import SummarizerAgent
from agents.image_gen import ImageGenAgent
from agents.video_agent import VideoAgent
from agents.fact_checker import FactCheckerAgent
from agents.social_poster import SocialPosterAgent

logger = logging.getLogger("orchestrator")


class Orchestrator:
    """
    Master coordinator for the Anim Sport pipeline.

    Flow:
      Agent 1: NewsFetcher   — RSS fetch + Pexels image   (sequential)
      Agent 2: Summarizer    — Claude Thai summary         (sequential)
      Agent 3a: ImageGen  ┐
      Agent 3b: VideoAgent├─ parallel
      Agent 4:  FactChecker┘
      Agent 5: SocialPoster  — FB + IG + YouTube          (sequential)
    """

    def __init__(self):
        self.fetcher = NewsFetcherAgent()
        self.summarizer = SummarizerAgent()
        self.image_gen  = ImageGenAgent()
        self.video_agent = VideoAgent()
        self.fact_checker = FactCheckerAgent()
        self.poster = SocialPosterAgent()

    async def run(self, sport: str = "football") -> PipelineResult:
        result = PipelineResult(sport=sport)

        try:
            # ── Step 1: Fetch ─────────────────────────────────────────────────
            logger.info(f"── Step 1: NewsFetcher [{sport}] ──")
            fetched = await self.fetcher.run(sport=sport)

            # ── Step 2: Summarize ─────────────────────────────────────────────
            logger.info("── Step 2: Summarizer ──")
            summary = await self.summarizer.run(fetched)
            result.summary = summary

            # ── Step 3 + 4: Parallel — ImageGen, VideoAgent, FactChecker ─────
            logger.info("── Step 3+4: ImageGen + VideoAgent + FactChecker (parallel) ──")
            img_task     = asyncio.create_task(self.image_gen.run(summary))
            video_task   = asyncio.create_task(self.video_agent.run(summary, fetched))
            checker_task = asyncio.create_task(self.fact_checker.run(summary))

            img_res, vid_res, fact_res = await asyncio.gather(
                img_task, video_task, checker_task,
                return_exceptions=True,
            )

            # ImageGen failure is fatal (need image to post)
            if isinstance(img_res, Exception):
                raise img_res

            # VideoAgent / FactChecker failures are non-fatal
            if isinstance(vid_res, Exception):
                logger.warning(f"VideoAgent raised: {vid_res}")
                vid_res = VideoResult(status=AgentStatus.FAILED, error=str(vid_res))

            if isinstance(fact_res, Exception):
                logger.warning(f"FactChecker raised: {fact_res}")
                fact_res = FactCheckResult(passed=True, score=0, issues=[str(fact_res)])

            result.image      = img_res
            result.video      = vid_res
            result.fact_check = fact_res

            final_summary = fact_res.corrected_summary or summary
            if fact_res.corrected_summary:
                logger.info("Using fact-checker corrected summary")

            # ── Step 5: Post ──────────────────────────────────────────────────
            logger.info("── Step 5: SocialPoster ──")
            posts = await self.poster.run(final_summary, img_res, vid_res)
            result.posts = posts

            ok  = [p for p in posts if p.success]
            bad = [p for p in posts if not p.success]
            logger.info(f"Posted {len(ok)}/{len(posts)} platforms")
            for p in ok:
                logger.info(f"  ✓ {p.platform}: post_id={p.post_id}")
            for p in bad:
                logger.error(f"  ✗ {p.platform} FAILED: {p.error}")

        except Exception as e:
            logger.error(f"Pipeline error [{sport}]: {e}", exc_info=True)
            result.errors.append(str(e))

        return result
