from app.notify.base import Notifier


class TelegramNotifier(Notifier):
    async def info(self, message: str) -> None:
        raise NotImplementedError("Telegram notifier is reserved for a future version.")

    async def warn(self, message: str) -> None:
        raise NotImplementedError("Telegram notifier is reserved for a future version.")

    async def error(self, message: str) -> None:
        raise NotImplementedError("Telegram notifier is reserved for a future version.")
