from app.notify.base import Notifier
from app.services.settings_service import SettingsService

FAILURE_COUNT_KEY = "youtube_read_failure_count"
FAILURE_THRESHOLD = 3


class YouTubeReadAlert:
    def __init__(self, config: SettingsService, notifier: Notifier, count_key: str = FAILURE_COUNT_KEY):
        self.config = config
        self.notifier = notifier
        self.count_key = count_key

    async def record(self, failure: str | None) -> None:
        count = self.config.get_int(self.count_key, 0)
        if failure is None:
            if count:
                self.config.set(self.count_key, "0")
            return
        if count >= FAILURE_THRESHOLD:
            return

        count += 1
        if count == FAILURE_THRESHOLD:
            await self.notifier.warn(
                f"搬运机连续 {count} 轮读取 YouTube 失败。最近一次失败在{failure}。"
                "请查看腾讯云服务日志。"
            )
        self.config.set(self.count_key, str(count))
