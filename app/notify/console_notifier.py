import logging

from app.notify.base import Notifier

logger = logging.getLogger("notifier")


class ConsoleNotifier(Notifier):
    async def info(self, message: str) -> None:
        logger.info(message)

    async def warn(self, message: str) -> None:
        logger.warning(message)

    async def error(self, message: str) -> None:
        logger.error(message)
