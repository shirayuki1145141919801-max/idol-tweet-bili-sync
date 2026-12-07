class Notifier:
    async def info(self, message: str) -> None:
        raise NotImplementedError

    async def warn(self, message: str) -> None:
        raise NotImplementedError

    async def error(self, message: str) -> None:
        raise NotImplementedError
