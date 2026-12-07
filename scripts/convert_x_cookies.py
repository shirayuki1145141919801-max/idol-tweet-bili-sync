import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401


INPUT_PATH = Path("storage/x-cookies-manual.json")
OUTPUT_PATH = Path("storage/x-auth.json")
IMPORTANT_COOKIES = {"auth_token", "ct0", "twid"}


def main() -> None:
    if not INPUT_PATH.exists():
        raise SystemExit(f"找不到 {INPUT_PATH}，请先导出 x.com cookies 并保存到该路径。")

    data = json.loads(INPUT_PATH.read_text(encoding="utf-8"))
    raw_cookies = normalize_cookie_export(data)
    cookies = [to_playwright_cookie(cookie) for cookie in raw_cookies]
    cookies = [cookie for cookie in cookies if cookie is not None]

    if not cookies:
        raise SystemExit("没有从导出文件中识别到 cookie。")

    names = {cookie["name"] for cookie in cookies}
    missing = sorted(IMPORTANT_COOKIES - names)
    if missing:
        print(f"警告：缺少关键 cookie：{', '.join(missing)}。如果同步失败，请重新导出当前 x.com 站点 cookies。")

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(
        json.dumps({"cookies": cookies, "origins": []}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"已生成 {OUTPUT_PATH}，共写入 {len(cookies)} 个 X/Twitter cookie。")


def normalize_cookie_export(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in ("cookies", "data"):
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        if all(isinstance(value, dict) for value in data.values()):
            return [value for value in data.values() if isinstance(value, dict)]
    return []


def to_playwright_cookie(cookie: dict[str, Any]) -> dict[str, Any] | None:
    name = str(cookie.get("name") or "").strip()
    value = str(cookie.get("value") or "")
    domain = str(cookie.get("domain") or ".x.com").strip()
    if not name:
        return None
    if not is_x_domain(domain):
        return None

    expires = cookie.get("expires", cookie.get("expirationDate", -1))
    try:
        expires = float(expires)
    except (TypeError, ValueError):
        expires = -1

    return {
        "name": name,
        "value": value,
        "domain": domain,
        "path": str(cookie.get("path") or "/"),
        "expires": expires,
        "httpOnly": bool(cookie.get("httpOnly", cookie.get("http_only", False))),
        "secure": bool(cookie.get("secure", True)),
        "sameSite": normalize_same_site(cookie.get("sameSite", cookie.get("same_site", "Lax"))),
    }


def normalize_same_site(value: Any) -> str:
    normalized = str(value or "Lax").lower()
    if "strict" in normalized:
        return "Strict"
    if "none" in normalized or "no_restriction" in normalized:
        return "None"
    return "Lax"


def is_x_domain(domain: str) -> bool:
    clean = domain.lstrip(".").lower()
    return clean == "x.com" or clean.endswith(".x.com") or clean == "twitter.com" or clean.endswith(".twitter.com")


if __name__ == "__main__":
    main()
