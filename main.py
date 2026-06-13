"""
Anim Sport v2 — Autonomous news-to-social pipeline.

Runs every 6 hours via APScheduler.
Also serves /output/* as static files so Instagram Reels can reference
videos by public URL (set PUBLIC_BASE_URL in .env to your Railway domain).
"""

import asyncio
import logging
import os
from datetime import datetime
from pathlib import Path

from aiohttp import web
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dotenv import load_dotenv

from orchestrator import Orchestrator

load_dotenv()
Path("output").mkdir(exist_ok=True)

logging.basicConfig(
    format="%(asctime)s | %(name)-20s | %(levelname)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("main")

SPORTS = ["football"]

# Post at 06:00, 09:00, 12:00, 15:00, 18:00, 21:00 Bangkok time (every 3 hours)
POST_HOURS = [6, 9, 12, 15, 18, 21]


# ── Pipeline job ──────────────────────────────────────────────────────────────

async def run_pipeline() -> None:
    logger.info("=" * 60)
    logger.info(f"Pipeline started at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info("=" * 60)

    orch = Orchestrator()

    for sport in SPORTS:
        try:
            result = await orch.run(sport=sport)

            ok  = [p for p in result.posts if p.success]
            bad = [p for p in result.posts if not p.success]

            logger.info(
                f"[{sport}] "
                f"summary={'✓' if result.summary else '✗'}  "
                f"image={'✓' if result.image and result.image.success else '✗'}  "
                f"video={'✓' if result.video and result.video.success else '✗'}  "
                f"posts={len(ok)}/{len(result.posts)}"
            )
            if result.errors:
                for err in result.errors:
                    logger.error(f"[{sport}] Error: {err}")

        except Exception as e:
            logger.error(f"[{sport}] Unhandled exception: {e}", exc_info=True)

    logger.info("Pipeline complete")


# ── HTTP server ───────────────────────────────────────────────────────────────

async def health(request: web.Request) -> web.Response:
    return web.json_response({
        "status":    "ok",
        "service":   "anim-sport-v2",
        "schedule":  f"daily at {POST_HOURS} Bangkok time",
        "sports":    SPORTS,
        "focus":     "FIFA World Cup 2026",
    })


def build_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/health", health)
    # Serve generated images/videos publicly (needed for Instagram Reels URL)
    app.router.add_static("/output", "output", show_index=False)
    return app


# ── Entry point ───────────────────────────────────────────────────────────────

async def main() -> None:
    # HTTP server
    app    = build_app()
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", 8080))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    logger.info(f"HTTP server listening on :{port}")

    # Scheduler — 6 posts/day at fixed Bangkok times (every 3 hours)
    scheduler = AsyncIOScheduler(timezone="Asia/Bangkok")
    for hour in POST_HOURS:
        scheduler.add_job(
            run_pipeline,
            "cron",
            hour=hour,
            minute=0,
            id=f"news_pipeline_{hour:02d}00",
        )
    # Fire immediately on startup so we don't wait until the next scheduled slot
    scheduler.add_job(run_pipeline, "date", id="news_pipeline_startup",
                      run_date=datetime.now())
    scheduler.start()
    logger.info(f"Scheduler started — pipeline at {POST_HOURS} Bangkok time")

    # Keep process alive
    try:
        await asyncio.Event().wait()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Shutting down...")
    finally:
        scheduler.shutdown(wait=False)
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
