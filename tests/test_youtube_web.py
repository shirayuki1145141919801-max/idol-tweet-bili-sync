import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.db.models import YouTubeMonitor, YouTubeVideo
from app.db.session import get_session
from app.services.settings_service import SettingsService
from app.web.youtube_routes import router

CHANNEL = "UCGvqjigtg9uGXHwqT27wS9A"


class YouTubeWebTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(self.engine.dispose)
        SQLModel.metadata.create_all(self.engine)
        app = FastAPI()
        app.include_router(router)
        def session():
            with Session(self.engine) as session:
                yield session
        app.dependency_overrides[get_session] = session
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        with Session(self.engine) as session:
            SettingsService(session).set("auto_publish_enabled", "true")

    def test_video_page_renders_both_empty_and_review_queue(self):
        response = self.client.get("/youtube")
        self.assertEqual(response.status_code, 200)
        self.assertIn("YouTube 翻唱", response.text)
        with Session(self.engine) as session:
            session.add(YouTubeVideo(video_id="MW9d0zrkr_8", channel_id=CHANNEL,
                                     source_url="https://www.youtube.com/watch?v=MW9d0zrkr_8",
                                     source_title="FIRE BIRD cover", status="needs_review", description="<script>alert(1)</script>"))
            session.commit()
        response = self.client.get("/youtube")
        self.assertIn("保存并重新入队", response.text)
        self.assertNotIn("<script>alert(1)</script>", response.text)

    def test_video_settings_preserve_x_switch_and_activation_time(self):
        response = self.client.post("/youtube/settings", data={"enabled": "on"}, follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        with Session(self.engine) as session:
            original_time = session.get(YouTubeMonitor, CHANNEL).started_at
        self.client.post("/youtube/settings", data={"enabled": "on", "auto": "on"})
        with Session(self.engine) as session:
            config = SettingsService(session)
            self.assertTrue(config.auto_publish_enabled())
            self.assertTrue(config.get_bool("youtube_auto_publish_enabled", False))
            self.assertEqual(session.get(YouTubeMonitor, CHANNEL).started_at, original_time)

    def test_uncertain_submission_must_be_resolved_before_reenable(self):
        with Session(self.engine) as session:
            session.add(YouTubeVideo(video_id="MW9d0zrkr_8", channel_id=CHANNEL, source_url="https://www.youtube.com/watch?v=MW9d0zrkr_8", status="unknown"))
            session.commit()
        response = self.client.post("/youtube/settings", data={"enabled": "on", "auto": "on"})
        self.assertEqual(response.status_code, 400)
        response = self.client.post("/youtube/MW9d0zrkr_8/resolve", data={"bili_url": "https://www.bilibili.com/video/BV1234567890"}, follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        with Session(self.engine) as session:
            self.assertEqual(session.get(YouTubeVideo, "MW9d0zrkr_8").status, "submitted")

    def test_submitted_and_baseline_videos_cannot_be_requeued(self):
        for status in ["submitted", "baseline", "unknown", "uploading", "skipped"]:
            with self.subTest(status=status):
                with Session(self.engine) as session:
                    row = session.get(YouTubeVideo, "MW9d0zrkr_8") or YouTubeVideo(video_id="MW9d0zrkr_8", channel_id=CHANNEL, source_url="https://www.youtube.com/watch?v=MW9d0zrkr_8")
                    row.status = status
                    session.add(row)
                    session.commit()
                response = self.client.post("/youtube/MW9d0zrkr_8/review", data={"song_name": "FIRE BIRD", "description": "原文 https://example.com/full"})
                self.assertEqual(response.status_code, 400)

    def test_active_upload_cannot_be_manually_resolved(self):
        with Session(self.engine) as session:
            session.add(YouTubeVideo(video_id="MW9d0zrkr_8", channel_id=CHANNEL,
                                     source_url="https://www.youtube.com/watch?v=MW9d0zrkr_8", status="uploading"))
            session.commit()
        response = self.client.post("/youtube/MW9d0zrkr_8/resolve", data={"not_submitted": "confirmed"})
        self.assertEqual(response.status_code, 400)
        with Session(self.engine) as session:
            self.assertEqual(session.get(YouTubeVideo, "MW9d0zrkr_8").status, "uploading")


if __name__ == "__main__":
    unittest.main()
