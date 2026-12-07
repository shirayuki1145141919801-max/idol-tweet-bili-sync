import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.bili.publisher import BiliPublisher


TEST_CONTENT = """【自动发布测试】

这是一条测试动态。
如果你看到这条内容，说明 Playwright 自动发布流程基本可用。

来源：本地测试
"""


def main() -> None:
    result = BiliPublisher().publish_dynamic(TEST_CONTENT)
    if result.ok:
        print(f"测试发布成功 screenshot={result.screenshot_path}")
    else:
        print(f"测试发布失败 reason={result.error} screenshot={result.screenshot_path}")


if __name__ == "__main__":
    main()
