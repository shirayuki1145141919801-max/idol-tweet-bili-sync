"""YouTube public feed, full descriptions and bounded media downloads."""

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

import httpx

from app.core.config import settings

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
CHANNEL_ID = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
DOWNLOAD_FORMAT = "bv*[ext=mp4][vcodec^=avc1][height<=1080]+ba[ext=m4a]/b[ext=mp4][height<=1080]"


class YouTubeError(RuntimeError):
    pass


@dataclass
class FeedVideo:
    video_id: str
    title: str
    published_at: datetime


@dataclass
class VideoMetadata:
    video_id: str
    channel_id: str
    title: str
    description: str
    thumbnail: str
    published_at: datetime | None
    live_status: str
    duration: float

    @property
    def source_url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"


def unwrap_youtube_redirect(url: str) -> str:
    parts = urlsplit(url)
    if parts.hostname in {"www.youtube.com", "youtube.com"} and parts.path == "/redirect":
        target = parse_qs(parts.query).get("q", [""])[0]
        if target.startswith(("https://", "http://")):
            return target
    return url


def restore_description_links(description: str, data: Any) -> str:
    """Read real targets from runs; YouTube offsets count UTF-16 code units."""
    replacements: dict[str, str] = {}

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            runs = value.get("runs")
            if isinstance(runs, list):
                for run in runs:
                    endpoint = run.get("navigationEndpoint", {}).get("urlEndpoint", {})
                    target = unwrap_youtube_redirect(str(endpoint.get("url") or ""))
                    label = run.get("text", "")
                    if label and target.startswith(("https://", "http://")):
                        replacements[label] = target
            content = value.get("content")
            if isinstance(content, str):
                encoded = content.encode("utf-16-le")
                for run in value.get("commandRuns", []):
                    target = run.get("onTap", {}).get("innertubeCommand", {}).get("urlEndpoint", {}).get("url", "")
                    target = unwrap_youtube_redirect(target)
                    start, length = run.get("startIndex"), run.get("length")
                    if isinstance(start, int) and isinstance(length, int) and target.startswith(("http://", "https://")):
                        label = encoded[start * 2:(start + length) * 2].decode("utf-16-le")
                        if label:
                            replacements[label] = target
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(data)
    # Replace whole URL tokens only: a label matching a prefix of an already
    # complete URL must not append the path a second time.
    return re.sub(r"https?://[^\s<>]+|www\.[^\s<>]+",
                  lambda m: unwrap_youtube_redirect(replacements.get(m[0], m[0])), description)


class _QuietLogger:
    def debug(self, *args):
        pass

    info = warning = error = debug


class YouTubeProvider:
    def __init__(self, channel_id: str | None = None):
        self.channel_id = channel_id or settings.youtube_channel_id
        if not CHANNEL_ID.fullmatch(self.channel_id):
            raise YouTubeError("YouTube 频道 ID 格式错误")

    def feed(self) -> list[FeedVideo]:
        with httpx.Client(timeout=30, follow_redirects=True) as client:
            response = client.get("https://www.youtube.com/feeds/videos.xml", params={"channel_id": self.channel_id})
            response.raise_for_status()
        root = ElementTree.fromstring(response.content)
        ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
        # YouTube Atom feeds use the channel's bare suffix on some responses.
        if root.findtext("yt:channelId", namespaces=ns) not in {self.channel_id, self.channel_id[2:]}:
            raise YouTubeError("YouTube feed 的频道不匹配")
        videos = []
        for entry in root.findall("atom:entry", ns):
            video_id = entry.findtext("yt:videoId", "", ns)
            if not VIDEO_ID.fullmatch(video_id):
                continue
            published = datetime.fromisoformat(entry.findtext("atom:published", "", ns).replace("Z", "+00:00"))
            videos.append(FeedVideo(video_id, entry.findtext("atom:title", "", ns), published.astimezone(timezone.utc).replace(tzinfo=None)))
        if not videos:
            raise YouTubeError("YouTube feed 没有视频；不建立空基线，请稍后检查频道")
        return sorted(videos, key=lambda video: video.published_at)

    def _options(self) -> dict:
        options = {"quiet": True, "no_warnings": True, "logger": _QuietLogger(), "noplaylist": True,
                   "socket_timeout": 30, "retries": 2, "fragment_retries": 2,
                   "extractor_retries": 1, "cachedir": False}
        node = shutil.which("node")
        if node:
            options["js_runtimes"] = {"node": {"path": node}}
        if settings.youtube_cookies_path:
            options["cookiefile"] = settings.youtube_cookies_path
        return options

    def _run_ytdlp(self, url: str, arguments: list[str], timeout: int) -> str:
        command = [settings.youtube_ytdlp_binary, "--ignore-config", "--no-playlist", "--no-cache-dir",
                   "--quiet", "--no-warnings", "--socket-timeout", "30", "--retries", "2",
                   "--fragment-retries", "2", "--extractor-retries", "1"]
        node = shutil.which("node")
        if node:
            command.extend(["--js-runtimes", f"node:{node}"])
        with TemporaryDirectory(prefix="idol-youtube-") as directory:
            if settings.youtube_cookies_path:
                cookies = Path(directory) / "cookies.txt"
                shutil.copyfile(settings.youtube_cookies_path, cookies)
                command.extend(["--cookies", str(cookies)])
            result = subprocess.run([*command, *arguments, "--", url], capture_output=True,
                                    encoding="utf-8", errors="replace", timeout=timeout, check=False)
        if result.returncode:
            raise YouTubeError(f"yt-dlp 执行失败，退出码 {result.returncode}")
        return result.stdout

    def metadata(self, video_id: str) -> VideoMetadata:
        if not VIDEO_ID.fullmatch(video_id):
            raise YouTubeError("YouTube 视频 ID 格式错误")
        url = f"https://www.youtube.com/watch?v={video_id}"
        try:
            if settings.youtube_ytdlp_binary:
                info = json.loads(self._run_ytdlp(
                    url, ["--simulate", "--dump-single-json", "--ignore-no-formats-error"], timeout=180,
                ))
            else:
                from yt_dlp import YoutubeDL

                with YoutubeDL({**self._options(), "skip_download": True, "ignore_no_formats_error": True}) as ydl:
                    info = ydl.extract_info(url, download=False)
            if info.get("channel_id") != self.channel_id or info.get("id") != video_id:
                raise YouTubeError("视频不属于配置的 YouTube 频道")
            description = str(info.get("description") or "")
            # The player's shortDescription is full-length. Page navigation endpoints
            # additionally recover URLs whose visible text was shortened by YouTube.
            with httpx.Client(timeout=30, follow_redirects=True) as client:
                response = client.get(url)
                response.raise_for_status()
            for pattern in (r"var ytInitialData\s*=\s*", r"window\[\"ytInitialData\"\]\s*=\s*"):
                match = re.search(pattern, response.text)
                if match:
                    data = json.JSONDecoder().raw_decode(response.text[match.end():])[0]
                    description = restore_description_links(description, data)
                    break
            stamp = info.get("release_timestamp") or info.get("timestamp")
            published = datetime.fromtimestamp(stamp, timezone.utc).replace(tzinfo=None) if stamp else None
            # Fall back to the feed's exact timestamp in the service if the player
            # only supplies a date; midnight would incorrectly discard new videos.
            return VideoMetadata(video_id, self.channel_id, str(info.get("title") or ""), description,
                                 str(info.get("thumbnail") or ""), published,
                                 str(info.get("live_status") or "unknown"), float(info.get("duration") or 0))
        except YouTubeError:
            raise
        except Exception as exc:
            raise YouTubeError(f"YouTube 元数据读取失败：{type(exc).__name__}") from None

    def download(self, metadata: VideoMetadata) -> tuple[Path, Path]:
        from PIL import Image

        if not shutil.which("ffmpeg"):
            raise YouTubeError("找不到 ffmpeg，请先安装并加入 PATH")
        if metadata.channel_id != self.channel_id or not VIDEO_ID.fullmatch(metadata.video_id):
            raise YouTubeError("视频来源校验失败")
        directory = Path(settings.youtube_storage_dir).resolve() / metadata.video_id
        directory.mkdir(parents=True, exist_ok=True)
        max_bytes = settings.youtube_max_video_mb * 1024 * 1024
        video = directory / f"{metadata.video_id}.mp4"

        def check_progress(status):
            if (status.get("downloaded_bytes") or 0) > max_bytes:
                raise YouTubeError("视频超过下载大小上限")

        if not video.exists():
            output = str(directory / "%(id)s.%(ext)s")
            try:
                if settings.youtube_ytdlp_binary:
                    self._run_ytdlp(metadata.source_url, ["--format", DOWNLOAD_FORMAT, "--output", output,
                                    "--merge-output-format", "mp4", "--max-filesize", str(max_bytes)], timeout=1800)
                else:
                    from yt_dlp import YoutubeDL

                    options = {**self._options(), "format": DOWNLOAD_FORMAT, "outtmpl": output,
                               "merge_output_format": "mp4", "max_filesize": max_bytes,
                               "progress_hooks": [check_progress]}
                    with YoutubeDL(options) as ydl:
                        ydl.download([metadata.source_url])
            except YouTubeError:
                raise
            except Exception as exc:
                raise YouTubeError(f"视频下载失败：{type(exc).__name__}") from None
        if not video.is_file() or not 0 < video.stat().st_size <= max_bytes:
            raise YouTubeError("未下载到完整 MP4 或视频超过大小上限")
        if not shutil.which("ffprobe"):
            raise YouTubeError("找不到 ffprobe，无法确认视频完整性；请安装完整 ffmpeg 工具包")
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video)],
                               capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
        if probe.returncode:
            raise YouTubeError("下载的 MP4 无法读取，请检查缓存视频")
        media = json.loads(probe.stdout)
        kinds = {stream.get("codec_type") for stream in media.get("streams", [])}
        if not {"audio", "video"}.issubset(kinds) or float(media.get("format", {}).get("duration", 0)) <= 0:
            raise YouTubeError("下载的视频缺少音轨、画面或有效时长")
        cover = directory / "cover.jpg"
        if not cover.exists():
            parts = urlsplit(metadata.thumbnail)
            if parts.scheme != "https" or parts.hostname not in {"i.ytimg.com", "img.youtube.com"}:
                raise YouTubeError("YouTube 缩略图地址异常")
            from io import BytesIO
            with httpx.Client(timeout=30) as client:
                response = client.get(metadata.thumbnail)
                response.raise_for_status()
            with Image.open(BytesIO(response.content)) as image:
                image.convert("RGB").save(cover, "JPEG", quality=95)
        return video, cover
