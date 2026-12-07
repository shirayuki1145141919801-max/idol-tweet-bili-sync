from urllib.parse import quote

import httpx

from app.notify.base import Notifier

QQ_API_URL = "https://api.bot.qq.com"


async def get_qq_access_token(client: httpx.AsyncClient, app_id: str, client_secret: str) -> str:
    response = await client.post(
        "/app/getAppAccessToken", json={"appId": app_id, "clientSecret": client_secret},
    )
    response.raise_for_status()
    access_token = response.json().get("access_token")
    if not access_token:
        raise RuntimeError("QQ 开放平台未返回访问凭证，请核对 AppID 和 AppSecret。")
    return access_token


class QQNotifier(Notifier):
    def __init__(self, app_id: str, client_secret: str, user_openid: str):
        self.app_id = app_id.strip()
        self.client_secret = client_secret.strip()
        self.user_openid = user_openid.strip()

    async def info(self, message: str) -> None:
        if not all((self.app_id, self.client_secret, self.user_openid)):
            raise ValueError("请配置 QQ 机器人 AppID、ClientSecret 和收件 OpenID")

        async with httpx.AsyncClient(base_url=QQ_API_URL, timeout=15) as client:
            access_token = await get_qq_access_token(client, self.app_id, self.client_secret)
            response = await client.post(
                f"/v2/users/{quote(self.user_openid, safe='')}/messages",
                headers={"Authorization": f"QQBot {access_token}"},
                json={"msg_type": 0, "content": message},
            )
            response.raise_for_status()
            if not response.json().get("id"):
                raise RuntimeError("QQ 开放平台未确认私聊已发送")

    async def warn(self, message: str) -> None:
        await self.info(message)

    async def error(self, message: str) -> None:
        await self.info(message)
