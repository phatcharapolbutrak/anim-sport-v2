import os
import time
from pathlib import Path

import requests

from core.base_agent import BaseAgent
from core.models import NewsSummary, ImageResult, VideoResult, PostResult

FB_API      = "https://graph.facebook.com/v19.0"
YT_TOKEN_URL  = "https://oauth2.googleapis.com/token"
YT_UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"


class SocialPosterAgent(BaseAgent):
    """
    Agent 5 — Social Poster

    Posts to:
    - Facebook Page        (image, required)
    - Instagram            (image via FB CDN, or Reels if PUBLIC_BASE_URL set)
    - YouTube Shorts       (video, requires YOUTUBE_* credentials)
    """

    def __init__(self):
        super().__init__("SocialPoster")
        self.fb_page_id    = os.getenv("FB_PAGE_ID")
        self.fb_token      = os.getenv("FB_ACCESS_TOKEN")
        self.ig_account_id = os.getenv("IG_ACCOUNT_ID")
        self.yt_client_id  = os.getenv("YOUTUBE_CLIENT_ID")
        self.yt_secret     = os.getenv("YOUTUBE_CLIENT_SECRET")
        self.yt_refresh    = os.getenv("YOUTUBE_REFRESH_TOKEN")
        self.public_base   = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
        # Resolve page-scoped token once at startup (fixes deprecated publish_actions error)
        self.fb_page_token = self._resolve_page_token()
        self._log_config()

    async def execute(
        self,
        summary: NewsSummary,
        image: ImageResult,
        video: VideoResult = None,
    ) -> list[PostResult]:
        if not image.success:
            raise ValueError("ไม่มีภาพสำหรับโพส")

        caption = self._build_caption(summary)
        results = []

        # ── Facebook (image) ──────────────────────────────────────────────────
        fb_result, _ = self._post_facebook(image.image_path, caption)
        results.append(fb_result)

        # ── YouTube Shorts (video) ────────────────────────────────────────────
        if video and video.success:
            if self._yt_configured():
                results.append(self._post_youtube(
                    video.video_path, summary.headline, caption,
                ))
            else:
                self.logger.error(
                    "YouTube skipped — YOUTUBE_CLIENT_ID / CLIENT_SECRET / REFRESH_TOKEN not all set"
                )
        elif not video or not video.success:
            self.logger.warning("YouTube skipped — video generation failed or produced no file")

        # Instagram is disabled — posting to Facebook + YouTube Shorts only

        return results

    # ── Facebook ──────────────────────────────────────────────────────────────

    def _log_config(self) -> None:
        self.logger.info("── SocialPoster credential check ──")
        self.logger.info(f"  FB_PAGE_ID        : {'✓ set' if self.fb_page_id else '✗ MISSING'}")
        self.logger.info(f"  FB_ACCESS_TOKEN   : {'✓ set' if self.fb_token else '✗ MISSING'}")
        self.logger.info(f"  FB page token     : {'✓ resolved' if self.fb_page_token and self.fb_page_token != self.fb_token else ('✗ same as user token (exchange failed)' if self.fb_page_token else '✗ EMPTY')}")
        self.logger.info(f"  YOUTUBE_CLIENT_ID : {'✓ set' if self.yt_client_id else '✗ MISSING'}")
        self.logger.info(f"  YOUTUBE_CLIENT_SECRET: {'✓ set' if self.yt_secret else '✗ MISSING'}")
        self.logger.info(f"  YOUTUBE_REFRESH_TOKEN: {'✓ set' if self.yt_refresh else '✗ MISSING'}")
        self.logger.info(f"  GOOGLE_TTS_API_KEY: {'✓ set' if os.getenv('GOOGLE_TTS_API_KEY') else '✗ MISSING (gTTS fallback)'}")
        self.logger.info(f"  PUBLIC_BASE_URL   : {self.public_base or '(not set)'}")

    def _resolve_page_token(self) -> str:
        """
        Exchange a user access token for a Page access token.
        Page tokens carry pages_manage_posts permission automatically,
        avoiding the deprecated publish_actions error.
        Falls back to the raw FB_ACCESS_TOKEN if exchange fails.
        """
        if not self.fb_page_id or not self.fb_token:
            return self.fb_token or ""
        try:
            resp = requests.get(
                f"{FB_API}/{self.fb_page_id}",
                params={"fields": "access_token", "access_token": self.fb_token},
                timeout=10,
            )
            body = resp.json()
            page_token = body.get("access_token", "")
            if page_token:
                return page_token
            # Log whatever FB returned so the reason is visible in Railway logs
            self.logger.warning(
                f"FB page token exchange returned no token: {body}"
            )
        except Exception as e:
            self.logger.warning(f"FB page token exchange failed: {e}")
        return self.fb_token

    def _post_facebook(self, image_path: str, caption: str) -> tuple[PostResult, str]:
        if not self.fb_page_id or not self.fb_page_token:
            return (
                PostResult(platform="facebook", success=False,
                           error="FB_PAGE_ID หรือ FB_ACCESS_TOKEN ไม่ได้ตั้งค่า"),
                "",
            )
        try:
            with open(image_path, "rb") as f:
                resp = requests.post(
                    f"{FB_API}/{self.fb_page_id}/photos",
                    data={"caption": caption, "access_token": self.fb_page_token},
                    files={"source": f},
                    timeout=30,
                )
            data = resp.json()
            if "error" in data:
                return (
                    PostResult(platform="facebook", success=False,
                               error=data["error"]["message"]),
                    "",
                )
            photo_id = data.get("id", "")
            post_id  = data.get("post_id") or photo_id
            self.logger.info(f"Facebook posted: {post_id}")
            return PostResult(platform="facebook", post_id=post_id, success=True), photo_id
        except Exception as e:
            return PostResult(platform="facebook", success=False, error=str(e)), ""

    def _get_fb_photo_url(self, photo_id: str) -> str:
        try:
            resp = requests.get(
                f"{FB_API}/{photo_id}",
                params={"fields": "images", "access_token": self.fb_page_token},
                timeout=15,
            )
            images = resp.json().get("images", [])
            if images:
                return images[0].get("source", "")
        except Exception as e:
            self.logger.warning(f"Could not fetch FB photo URL: {e}")
        return ""

    # ── Instagram router ──────────────────────────────────────────────────────

    def _instagram(
        self,
        caption: str,
        video: VideoResult,
        fb_photo_id: str,
    ) -> PostResult:
        # Prefer Reels if we have a video and a public URL
        if video and video.success:
            video_url = self._public_url(video.video_path)
            if video_url:
                return self._post_instagram_reels(video_url, caption)

        # Fall back to image post via Facebook CDN URL
        if fb_photo_id:
            photo_url = self._get_fb_photo_url(fb_photo_id)
            if photo_url:
                return self._post_instagram_image(photo_url, caption)

        return PostResult(
            platform="instagram", success=False,
            error="ไม่มี public URL สำหรับโพส Instagram (ตั้งค่า PUBLIC_BASE_URL)",
        )

    # ── Instagram image post ──────────────────────────────────────────────────

    def _post_instagram_image(self, image_url: str, caption: str) -> PostResult:
        try:
            container = requests.post(
                f"{FB_API}/{self.ig_account_id}/media",
                data={
                    "image_url": image_url,
                    "caption":   caption,
                    "access_token": self.fb_token,
                },
                timeout=30,
            ).json()
            if "error" in container:
                return PostResult(platform="instagram", success=False,
                                  error=container["error"]["message"])

            creation_id = container.get("id", "")
            if not creation_id:
                return PostResult(platform="instagram", success=False,
                                  error="No creation_id from Instagram")

            publish = requests.post(
                f"{FB_API}/{self.ig_account_id}/media_publish",
                data={"creation_id": creation_id, "access_token": self.fb_token},
                timeout=30,
            ).json()
            if "error" in publish:
                return PostResult(platform="instagram", success=False,
                                  error=publish["error"]["message"])

            post_id = publish.get("id", "")
            self.logger.info(f"Instagram image posted: {post_id}")
            return PostResult(platform="instagram", post_id=post_id, success=True)
        except Exception as e:
            return PostResult(platform="instagram", success=False, error=str(e))

    # ── Instagram Reels ───────────────────────────────────────────────────────

    def _post_instagram_reels(self, video_url: str, caption: str) -> PostResult:
        try:
            # Step 1: Create Reels container
            container = requests.post(
                f"{FB_API}/{self.ig_account_id}/media",
                data={
                    "media_type":    "REELS",
                    "video_url":     video_url,
                    "caption":       caption,
                    "share_to_feed": "true",
                    "access_token":  self.fb_token,
                },
                timeout=30,
            ).json()
            if "error" in container:
                return PostResult(platform="instagram_reels", success=False,
                                  error=container["error"]["message"])

            creation_id = container.get("id", "")
            if not creation_id:
                return PostResult(platform="instagram_reels", success=False,
                                  error="No creation_id from Instagram Reels")

            # Step 2: Poll until processing is FINISHED (max 90 s)
            for _ in range(18):
                time.sleep(5)
                status = requests.get(
                    f"{FB_API}/{creation_id}",
                    params={"fields": "status_code", "access_token": self.fb_token},
                    timeout=15,
                ).json()
                code = status.get("status_code", "")
                if code == "FINISHED":
                    break
                if code == "ERROR":
                    return PostResult(platform="instagram_reels", success=False,
                                      error="Instagram video processing error")

            # Step 3: Publish
            publish = requests.post(
                f"{FB_API}/{self.ig_account_id}/media_publish",
                data={"creation_id": creation_id, "access_token": self.fb_token},
                timeout=30,
            ).json()
            if "error" in publish:
                return PostResult(platform="instagram_reels", success=False,
                                  error=publish["error"]["message"])

            post_id = publish.get("id", "")
            self.logger.info(f"Instagram Reels posted: {post_id}")
            return PostResult(platform="instagram_reels", post_id=post_id, success=True)
        except Exception as e:
            return PostResult(platform="instagram_reels", success=False, error=str(e))

    # ── YouTube Shorts ────────────────────────────────────────────────────────

    def _yt_configured(self) -> bool:
        return bool(self.yt_client_id and self.yt_secret and self.yt_refresh)

    def _yt_access_token(self) -> str:
        resp = requests.post(YT_TOKEN_URL, data={
            "client_id":     self.yt_client_id,
            "client_secret": self.yt_secret,
            "refresh_token": self.yt_refresh,
            "grant_type":    "refresh_token",
        }, timeout=15)
        return resp.json().get("access_token", "")

    def _post_youtube(self, video_path: str, title: str, description: str) -> PostResult:
        try:
            access_token = self._yt_access_token()
            if not access_token:
                return PostResult(platform="youtube", success=False,
                                  error="ไม่สามารถรับ YouTube access token")

            headers = {
                "Authorization":          f"Bearer {access_token}",
                "Content-Type":           "application/json",
                "X-Upload-Content-Type":  "video/mp4",
            }
            metadata = {
                "snippet": {
                    "title":           f"{title[:90]} #Shorts",
                    "description":     f"{description}\n\n#AnimSport #WorldCup2026 #FIFA2026 #Shorts",
                    "tags":            ["AnimSport", "Shorts", "WorldCup2026", "FIFA2026", "ฟุตบอลโลก2026", "บอลโลก"],
                    "categoryId":      "17",
                    "defaultLanguage": "th",
                },
                "status": {
                    "privacyStatus":             "public",
                    "selfDeclaredMadeForKids":   False,
                },
            }

            init = requests.post(
                f"{YT_UPLOAD_URL}?uploadType=resumable&part=snippet,status",
                json=metadata, headers=headers, timeout=30,
            )
            upload_url = init.headers.get("Location", "")
            if not upload_url:
                return PostResult(platform="youtube", success=False,
                                  error=f"No upload URL: {init.text[:200]}")

            with open(video_path, "rb") as f:
                video_data = f.read()

            upload = requests.put(
                upload_url, data=video_data,
                headers={"Content-Type": "video/mp4"},
                timeout=300,
            )
            data = upload.json()
            if "id" in data:
                self.logger.info(f"YouTube Shorts posted: {data['id']}")
                return PostResult(platform="youtube", post_id=data["id"], success=True)

            err = data.get("error", {}).get("message", str(data)[:200])
            return PostResult(platform="youtube", success=False, error=err)
        except Exception as e:
            return PostResult(platform="youtube", success=False, error=str(e))

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _public_url(self, video_path: str) -> str:
        if not self.public_base:
            return ""
        filename = Path(video_path).name
        return f"{self.public_base}/output/{filename}"

    def _build_caption(self, summary: NewsSummary) -> str:
        lines = [
            summary.caption,
            "",
            f"📌 {summary.what}",
            f"📍 {summary.where}  |  🕐 {summary.when}",
            f"💡 {summary.why}",
            "",
            summary.hashtags,
        ]
        return "\n".join(lines)
