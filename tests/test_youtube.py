import asyncio
import json
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from sqlmodel import Session, SQLModel, create_engine, select

from app.bili.video_publisher import BiliVideoPublisher, VideoFormError, VideoPublishResult
from app.core.config import settings
from app.db.models import Setting, Tweet, YouTubeMonitor, YouTubeVideo, utcnow
from app.notify.base import Notifier
from app.services.scheduler_service import SchedulerService
from app.services.settings_service import SettingsService
from app.services.youtube_read_alert import FAILURE_COUNT_KEY, YouTubeReadAlert
from app.services.youtube_service import YouTubeService, make_submission, song_name
from app.sources.youtube_provider import FeedVideo, VideoMetadata, YouTubeProvider, YouTubeError, restore_description_links

CHANNEL = "UCGvqjigtg9uGXHwqT27wS9A"
VIDEO = "MW9d0zrkr_8"


def metadata(video_id=VIDEO, **changes):
    values = dict(video_id=video_id, channel_id=CHANNEL,
                  title="【歌ってみた】 FIRE BIRD  covered by 有世華望",
                  description="原曲\nhttps://www.youtube.com/watch?v=iYBt-rlYu1A\n\n制作\nhttps://twitter.com/kanon_alise",
                  thumbnail="https://i.ytimg.com/vi/MW9d0zrkr_8/maxresdefault.jpg",
                  published_at=utcnow(), live_status="not_live", duration=324)
    values.update(changes)
    return VideoMetadata(**values)


def queued_video(**changes):
    info = metadata()
    fields, _ = make_submission(info)
    values = dict(video_id=VIDEO, channel_id=CHANNEL, source_url=info.source_url,
                  source_title=info.title, status="queued", scheduled_at=utcnow() - timedelta(minutes=1),
                  published_at=info.published_at, **fields)
    values.update(changes)
    return YouTubeVideo(**values)


class DescriptionTests(unittest.TestCase):
    def test_feed_supports_youtube_bare_channel_id_but_rejects_another_channel(self):
        for actual_id in [CHANNEL, CHANNEL[2:], "other-channel"]:
            with self.subTest(channel=actual_id):
                response = MagicMock()
                response.content = f'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
                    <yt:channelId>{actual_id}</yt:channelId><entry><yt:videoId>{VIDEO}</yt:videoId><title>FIRE BIRD cover</title><published>2026-11-14T10:00:00Z</published></entry></feed>'''.encode()
                with patch("app.sources.youtube_provider.httpx.Client") as client:
                    client.return_value.__enter__.return_value.get.return_value = response
                    if actual_id == "other-channel":
                        with self.assertRaises(YouTubeError):
                            YouTubeProvider(CHANNEL).feed()
                    else:
                        self.assertEqual(YouTubeProvider(CHANNEL).feed()[0].video_id, VIDEO)

    def test_full_source_description_is_not_translated_or_truncated(self):
        info = metadata()
        payload, reason = make_submission(info)
        self.assertIsNone(reason)
        self.assertEqual(payload["title"], "【有世華望】FIRE BIRD")
        self.assertEqual(json.loads(payload["tags_json"]), ["COVER", "FIRE BIRD", "有世華望"])
        self.assertEqual(payload["description"], info.description)

    def test_song_names_in_explicit_cover_titles(self):
        for title, expected in [
            ("【歌ってみた】 Happy Halloween  covered by 有世華望", "Happy Halloween"),
            ("【歌ってみた】 DEMON'S SHOT covered by 有世華望", "DEMON'S SHOT"),
            ("FIRE BIRD / covered by 有世華望", "FIRE BIRD"),
            ("[COVER] FIRE BIRD - 有世華望", "FIRE BIRD"),
        ]:
            with self.subTest(title=title):
                self.assertEqual(song_name(title, "有世華望"), expected)

    def test_oversize_description_is_kept_for_review(self):
        info = metadata(description="あ" * 2001 + "\nhttps://example.com/full")
        payload, reason = make_submission(info)
        self.assertIn("2000", reason)
        self.assertEqual(payload["description"], info.description)

    def test_unresolved_shortened_link_is_not_published(self):
        _, reason = make_submission(metadata(description="原曲 https://example.com/long…"))
        self.assertIn("缩略", reason)

    def test_long_or_ambiguous_song_goes_to_review(self):
        for title in ["【歌ってみた】" + "長" * 21 + " covered by 有世華望", "Artist / Song (cover by 有世華望)"]:
            with self.subTest(title=title):
                self.assertIsNotNone(make_submission(metadata(title=title))[1])

    def test_utf16_offsets_after_emoji_restore_actual_target(self):
        content = "💫 原曲 https://youtu.be/abc…"
        label = "https://youtu.be/abc…"
        target = "https://www.youtube.com/watch?v=iYBt-rlYu1A"
        start = len(content[:content.index(label)].encode("utf-16-le")) // 2
        data = {"attributedDescriptionBodyText": {"content": content, "commandRuns": [
            {"startIndex": start, "length": len(label), "onTap": {"innertubeCommand": {"urlEndpoint": {
                "url": "https://www.youtube.com/redirect?q=https%3A%2F%2Fwww.youtube.com%2Fwatch%3Fv%3DiYBt-rlYu1A"
            }}}}
        ]}}
        self.assertEqual(restore_description_links(content, data), "💫 原曲 " + target)

    def test_runs_restore_full_link_without_following_external_sites(self):
        data = {"runs": [{"text": "https://site.example/…", "navigationEndpoint": {"urlEndpoint": {"url": "https://site.example/complete/path?q=1"}}}]}
        self.assertEqual(restore_description_links("原曲 https://site.example/…", data), "原曲 https://site.example/complete/path?q=1")

    def test_complete_url_is_not_replaced_by_a_matching_prefix(self):
        data = {"runs": [{"text": "https://site.example", "navigationEndpoint": {
            "urlEndpoint": {"url": "https://site.example/profile"}}}]}
        self.assertEqual(restore_description_links("https://site.example/profile", data), "https://site.example/profile")


class YouTubeQueueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        SQLModel.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.session.close)
        self.config = SettingsService(self.session)
        self.config.set("youtube_enabled", "true")
        self.config.set("youtube_auto_publish_enabled", "true")
        self.config.set("auto_publish_enabled", "true")
        self.provider = MagicMock(channel_id=CHANNEL)
        self.provider.feed.return_value = []
        self.service = YouTubeService(self.session, self.provider)

    def add_monitor(self):
        self.session.add(YouTubeMonitor(channel_id=CHANNEL, started_at=utcnow() - timedelta(days=1)))
        self.session.commit()

    async def test_first_scan_baselines_existing_cover_without_upload(self):
        info = metadata(published_at=utcnow() - timedelta(days=1))
        self.provider.feed.return_value = [FeedVideo(VIDEO, info.title, info.published_at)]
        self.provider.metadata.return_value = info
        self.assertEqual(await self.service.sync(), 0)
        self.assertEqual(self.session.get(YouTubeVideo, VIDEO).status, "baseline")
        self.provider.download.assert_not_called()
        self.assertEqual(await self.service.publish_one(), 0)

    async def test_new_cover_queues_once_and_preserves_x_data(self):
        self.add_monitor()
        self.session.add(Tweet(tweet_id="existing-x-id", idol_id=1, original_text="old tweet", tweet_url="https://x.com/a/status/1"))
        self.session.commit()
        info = metadata()
        self.provider.feed.return_value = [FeedVideo(VIDEO, info.title, info.published_at)]
        self.provider.metadata.return_value = info
        self.assertEqual(await self.service.sync(), 1)
        self.assertEqual(await self.service.sync(), 0)
        self.assertEqual(self.provider.metadata.call_count, 1)
        self.assertEqual(self.session.get(YouTubeVideo, VIDEO).status, "queued")
        self.assertEqual(len(self.session.exec(select(Tweet)).all()), 1)
        self.assertTrue(self.config.auto_publish_enabled())

    async def test_stream_and_non_cover_are_skipped(self):
        self.add_monitor()
        self.provider.feed.return_value = [FeedVideo(VIDEO, "【歌枠】cover 曲を歌う", utcnow()), FeedVideo("C7OfRzwH8dM", "Original song", utcnow())]
        self.assertEqual(await self.service.sync(), 0)
        self.provider.metadata.assert_not_called()
        self.assertEqual(self.session.get(YouTubeVideo, VIDEO).status, "skipped")

    async def test_live_archive_is_not_treated_as_single_cover(self):
        self.add_monitor()
        info = metadata(live_status="was_live")
        self.provider.feed.return_value = [FeedVideo(VIDEO, info.title, utcnow())]
        self.provider.metadata.return_value = info
        self.assertEqual(await self.service.sync(), 0)
        self.assertEqual(self.session.get(YouTubeVideo, VIDEO).status, "skipped")

    async def test_upcoming_cover_rechecked_after_it_leaves_feed(self):
        self.add_monitor()
        info = metadata(live_status="is_upcoming")
        self.provider.feed.return_value = [FeedVideo(VIDEO, info.title, utcnow())]
        self.provider.metadata.return_value = info
        await self.service.sync()
        self.assertEqual(self.session.get(YouTubeVideo, VIDEO).status, "upcoming")
        self.provider.feed.return_value = [FeedVideo("C7OfRzwH8dM", "Original song", utcnow())]
        self.provider.metadata.return_value = metadata()
        self.assertEqual(await self.service.sync(), 1)
        self.assertEqual(self.session.get(YouTubeVideo, VIDEO).status, "queued")

    async def test_metadata_failure_remains_pending_and_retries(self):
        self.add_monitor()
        self.provider.feed.return_value = [FeedVideo(VIDEO, metadata().title, utcnow())]
        self.provider.metadata.side_effect = RuntimeError("temporary")
        await self.service.sync()
        self.assertEqual(self.session.get(YouTubeVideo, VIDEO).status, "pending")
        self.assertIn(VIDEO, self.service.read_failure)
        self.provider.metadata.side_effect = None
        self.provider.metadata.return_value = metadata()
        self.assertEqual(await self.service.sync(), 1)
        self.assertIsNone(self.service.read_failure)

    async def test_feed_failure_is_identified_as_a_read_failure(self):
        self.provider.feed.side_effect = RuntimeError("temporary")
        with self.assertRaises(RuntimeError):
            await self.service.sync()
        self.assertIn("频道订阅源", self.service.read_failure)

    async def test_scheduler_sends_alert_after_three_youtube_read_failures(self):
        scheduler = SchedulerService()
        scheduler._youtube_notifier = AsyncMock(spec=Notifier)
        self.provider.feed.side_effect = RuntimeError("temporary")
        with patch("app.services.scheduler_service.engine", self.engine), patch(
            "app.services.youtube_service.YouTubeProvider", return_value=self.provider,
        ):
            await scheduler.youtube_sync_job()
            await scheduler.youtube_sync_job()
            scheduler._youtube_notifier.warn.assert_not_awaited()
            await scheduler.youtube_sync_job()
            scheduler._youtube_notifier.warn.assert_awaited_once()

    async def test_qq_recipient_retries_do_not_resend_to_other_recipients(self):
        with patch.multiple(settings, notify_provider="qq", qq_notify_openid="primary",
                            qq_notify_additional_openids="primary, secondary,secondary, "):
            scheduler = SchedulerService()
        self.assertEqual(len(scheduler._youtube_additional_notifiers), 1)
        secondary = next(iter(scheduler._youtube_additional_notifiers.values()))
        scheduler._youtube_notifier.warn = AsyncMock()
        secondary.warn = AsyncMock(side_effect=[RuntimeError("temporary send failure"), None])
        self.provider.feed.side_effect = RuntimeError("temporary read failure")
        with patch("app.services.scheduler_service.engine", self.engine), patch(
            "app.services.youtube_service.YouTubeProvider", return_value=self.provider,
        ):
            for _ in range(5):
                await scheduler.youtube_sync_job()
            scheduler._youtube_notifier.warn.assert_awaited_once()
            self.assertEqual(secondary.warn.await_count, 2)

    async def test_read_alert_is_sent_once_until_a_healthy_scan(self):
        notifier = AsyncMock(spec=Notifier)
        for index in range(5):
            with Session(self.engine) as session:
                await YouTubeReadAlert(SettingsService(session), notifier).record("视频详情")
            self.assertEqual(notifier.warn.await_count, int(index >= 2))

        alert = YouTubeReadAlert(self.config, notifier)
        await alert.record(None)
        self.assertEqual(self.config.get_int(FAILURE_COUNT_KEY, -1), 0)
        for _ in range(3):
            await alert.record("频道订阅源")
        self.assertEqual(notifier.warn.await_count, 2)

    async def test_read_alert_retries_failed_delivery(self):
        notifier = AsyncMock(spec=Notifier)
        notifier.warn.side_effect = [RuntimeError("network failure"), None]
        alert = YouTubeReadAlert(self.config, notifier)
        for _ in range(2):
            await alert.record("视频详情")
        with self.assertRaises(RuntimeError):
            await alert.record("视频详情")
        self.assertEqual(self.config.get_int(FAILURE_COUNT_KEY, -1), 2)
        await alert.record("视频详情")
        self.assertEqual(self.config.get_int(FAILURE_COUNT_KEY, -1), 3)

    async def test_disabled_monitor_never_calls_network(self):
        self.config.set("youtube_enabled", "false")
        await self.service.sync()
        await self.service.publish_one()
        self.provider.feed.assert_not_called()
        self.provider.download.assert_not_called()

    async def test_download_failure_pauses_only_youtube(self):
        self.session.add(queued_video())
        self.session.commit()
        self.provider.download.side_effect = RuntimeError("no disk")
        self.assertEqual(await self.service.publish_one(), 0)
        self.assertEqual(self.session.get(YouTubeVideo, VIDEO).status, "failed")
        self.assertFalse(self.config.get_bool("youtube_auto_publish_enabled", True))
        self.assertTrue(self.config.auto_publish_enabled())

    async def test_success_records_submitted_and_does_not_repeat(self):
        self.session.add(queued_video())
        self.session.commit()
        self.provider.download.return_value = ("video.mp4", "cover.jpg")
        result = VideoPublishResult("submitted", bili_url="https://www.bilibili.com/video/BV1234567890")
        with patch("app.bili.video_publisher.BiliVideoPublisher.publish", return_value=result) as publish:
            self.assertEqual(await self.service.publish_one(), 1)
            self.assertEqual(await self.service.publish_one(), 0)
            publish.assert_called_once()
        self.assertEqual(self.session.get(YouTubeVideo, VIDEO).bili_url, result.bili_url)

    async def test_uncertain_result_pauses_and_never_auto_retries(self):
        self.session.add(queued_video())
        self.session.commit()
        self.provider.download.return_value = ("video.mp4", "cover.jpg")
        with patch("app.bili.video_publisher.BiliVideoPublisher.publish", return_value=VideoPublishResult("unknown", "no feedback")) as publish:
            await self.service.publish_one()
            self.config.set("youtube_auto_publish_enabled", "true")
            await self.service.publish_one()
            publish.assert_called_once()
        self.assertFalse(self.config.get_bool("youtube_auto_publish_enabled", True))

    async def test_interrupted_upload_blocks_other_queued_submissions(self):
        self.session.add(queued_video(status="uploading"))
        self.session.add(queued_video(video_id="C7OfRzwH8dM"))
        self.session.commit()
        await self.service.publish_one()
        self.provider.download.assert_not_called()
        self.assertFalse(self.config.get_bool("youtube_auto_publish_enabled", True))

    async def test_startup_recovery_requires_manual_verification_and_preserves_x(self):
        self.session.add(queued_video(status="uploading"))
        self.session.commit()
        self.assertEqual(self.service.recover_interrupted_uploads(), 1)
        self.assertEqual(self.session.get(YouTubeVideo, VIDEO).status, "unknown")
        self.assertFalse(self.config.get_bool("youtube_auto_publish_enabled", True))
        self.assertTrue(self.config.auto_publish_enabled())
        self.assertEqual(self.service.recover_interrupted_uploads(), 0)

    async def test_publisher_exception_is_uncertain_not_safe_to_retry(self):
        self.session.add(queued_video())
        self.session.commit()
        self.provider.download.return_value = ("video.mp4", "cover.jpg")
        with patch("app.bili.video_publisher.BiliVideoPublisher.publish", side_effect=RuntimeError("browser stopped")):
            self.assertEqual(await self.service.publish_one(), 0)
        self.assertEqual(self.session.get(YouTubeVideo, VIDEO).status, "unknown")
        self.assertFalse(self.config.get_bool("youtube_auto_publish_enabled", True))

    async def test_future_release_is_held_until_public(self):
        self.add_monitor()
        info = metadata(published_at=utcnow() + timedelta(hours=1))
        self.provider.feed.return_value = [FeedVideo(VIDEO, info.title, info.published_at)]
        self.provider.metadata.return_value = info
        self.assertEqual(await self.service.sync(), 0)
        self.assertEqual(self.session.get(YouTubeVideo, VIDEO).status, "upcoming")


class SubmissionTests(unittest.TestCase):
    def test_wrong_tags_source_and_truncation_are_rejected(self):
        for changes in [
            {"tags_json": '["COVER", "FIRE BIRD", "wrong"]'},
            {"description": "原曲 https://example.com/a…"},
            {"source_url": "https://youtube.com/watch?v=other"},
            {"title": "wrong"},
        ]:
            with self.subTest(changes=changes):
                with self.assertRaises(VideoFormError):
                    BiliVideoPublisher.validate(queued_video(**changes))

    def test_submit_once_requires_positive_feedback(self):
        page = MagicMock()
        page.url = BiliVideoPublisher.upload_url
        page.locator.return_value.count.return_value = 0
        page.get_by_text.return_value.first.is_visible.return_value = False
        result = BiliVideoPublisher().submit_once(page)
        self.assertEqual(result.status, "unknown")
        page.locator.return_value.filter.return_value.click.assert_called_once()

    def test_submission_acceptance_response_persists_bv(self):
        page = MagicMock()
        callback = None
        def subscribe(event, handler):
            nonlocal callback
            callback = handler
        def click():
            callback(SimpleNamespace(url="https://member.bilibili.com/x/vu/web/add/v3", request=SimpleNamespace(method="POST"), json=lambda: {"code": 0, "data": {"bvid": "BV1234567890"}}))
        page.on.side_effect = subscribe
        page.locator.return_value.filter.return_value.click.side_effect = click
        result = BiliVideoPublisher().submit_once(page)
        self.assertEqual(result.status, "submitted")
        self.assertTrue(result.bili_url.endswith("BV1234567890"))


if __name__ == "__main__":
    unittest.main()
