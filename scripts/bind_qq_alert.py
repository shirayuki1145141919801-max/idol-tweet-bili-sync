"""Bind one QQ account and test an unsolicited private message before deploying alerts."""

import argparse
import asyncio
from contextlib import suppress
from getpass import getpass
import json
import os
from pathlib import Path
import secrets
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.notify.qq_notifier import QQ_API_URL, QQNotifier, get_qq_access_token

C2C_INTENT = 1 << 25
CONFIG_PATH = ROOT / "storage" / "qq-alert.env"
ADDITION_PATH = ROOT / "storage" / "qq-alert-addition.env"


async def wait_for_openid(app_id: str, secret: str, challenge: str, existing_openid: str | None = None) -> str:
    async with httpx.AsyncClient(base_url=QQ_API_URL, timeout=15) as client:
        token = await get_qq_access_token(client, app_id, secret)
        gateway = await client.get("/gateway", headers={"Authorization": f"QQBot {token}"})
        gateway.raise_for_status()
        url = gateway.json().get("url", "")

    endpoint = urlsplit(url)
    if endpoint.scheme != "wss" or not (endpoint.hostname or "").endswith(".qq.com"):
        raise RuntimeError("QQ 返回的事件网关地址异常。")

    async with connect(url, open_timeout=15, close_timeout=5) as socket:
        hello = json.loads(await asyncio.wait_for(socket.recv(), timeout=15))
        if hello.get("op") != 10:
            raise RuntimeError("QQ 事件网关握手失败。")
        interval = hello["d"]["heartbeat_interval"] / 1000
        sequence = None

        async def heartbeat():
            while True:
                await asyncio.sleep(interval)
                await socket.send(json.dumps({"op": 1, "d": sequence}))

        await socket.send(json.dumps({"op": 2, "d": {
            "token": f"QQBot {token}", "intents": C2C_INTENT, "shard": [0, 1], "properties": {},
        }}))
        heartbeat_task = asyncio.create_task(heartbeat())
        try:
            async for raw in socket:
                event = json.loads(raw)
                if event.get("s") is not None:
                    sequence = event["s"]
                if event.get("op") in (7, 9):
                    raise RuntimeError("QQ 要求重新连接，请核对机器人凭证和单聊权限后重试。")
                if event.get("op") == 1:
                    await socket.send(json.dumps({"op": 1, "d": sequence}))
                if event.get("t") == "READY":
                    direction = "请把这行只发给要添加的 QQ 用户，让对方私聊机器人" if existing_openid else "请私聊『搬运机提醒』并发送这一行"
                    print(f"{direction}：{challenge}", flush=True)
                if event.get("t") == "C2C_MESSAGE_CREATE":
                    message = event.get("d") or {}
                    if str(message.get("content", "")).strip() == challenge:
                        openid = (message.get("author") or {}).get("user_openid")
                        if openid == existing_openid:
                            print("收到的是已绑定账号的消息，继续等待新增收件人。", flush=True)
                            continue
                        if isinstance(openid, str) and openid:
                            return openid
        finally:
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError, ConnectionClosed):
                await heartbeat_task
    raise RuntimeError("QQ 事件连接已关闭，请重新运行绑定命令。")


def save_configuration(path: Path, values: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as file:
        file.writelines(f"{key}={json.dumps(value)}\n" for key, value in values.items())
    os.replace(file.name, path)


async def bind(app_id: str, secret: str) -> None:
    challenge = f"绑定搬运机 {secrets.token_hex(3)}"
    openid = await asyncio.wait_for(wait_for_openid(app_id, secret, challenge), timeout=240)
    await QQNotifier(app_id, secret, openid).info("搬运机提醒：QQ 主动私聊测试成功。")
    save_configuration(CONFIG_PATH, {"QQ_BOT_APP_ID": app_id, "QQ_BOT_CLIENT_SECRET": secret, "QQ_NOTIFY_OPENID": openid})
    print("QQ 已确认发送测试私聊，绑定配置已保存在本机。请在手机上核对消息。")


async def add_recipient() -> None:
    existing = dotenv_values(CONFIG_PATH, interpolate=False)
    app_id = existing.get("QQ_BOT_APP_ID")
    secret = existing.get("QQ_BOT_CLIENT_SECRET")
    original = existing.get("QQ_NOTIFY_OPENID")
    if not (app_id and secret and original):
        raise RuntimeError("缺少现有机器人绑定配置。")
    challenge = f"添加搬运机提醒 {secrets.token_hex(4)}"
    openid = await asyncio.wait_for(wait_for_openid(app_id, secret, challenge, original), timeout=900)
    await QQNotifier(app_id, secret, openid).info("搬运机提醒：新增收件人的 QQ 私聊测试成功。")
    save_configuration(ADDITION_PATH, {"QQ_NOTIFY_ADDITIONAL_OPENID": openid})
    print("新增收件人绑定和试发通过。原绑定已保留。", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--add-recipient", action="store_true", help="绑定一个新的告警收件人")
    args = parser.parse_args()
    try:
        if args.add_recipient:
            asyncio.run(add_recipient())
        else:
            app_id = input("机器人 AppID：").strip()
            secret = getpass("机器人 AppSecret（输入不显示）：").strip()
            if not app_id or not secret:
                raise SystemExit("AppID 和 AppSecret 都需要填写。")
            asyncio.run(bind(app_id, secret))
    except httpx.HTTPStatusError as exc:
        try:
            code = exc.response.json().get("code")
        except (ValueError, AttributeError):
            code = None
        suffix = f"，QQ 错误码 {code}" if type(code) is int else ""
        raise SystemExit(f"QQ 接口返回 HTTP {exc.response.status_code}{suffix}。") from None
    except ConnectionClosed as exc:
        code = exc.rcvd.code if exc.rcvd else "未返回"
        raise SystemExit(f"QQ 事件连接已关闭，关闭码 {code}。") from None
    except (asyncio.TimeoutError, httpx.TimeoutException):
        raise SystemExit("等待 QQ 接口或绑定消息超时，请重新运行命令。") from None
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
