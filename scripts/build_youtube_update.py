"""Build a scoped update without credentials or runtime data."""
import ast
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = (
    "app/core/config.py",
    "app/db/models.py",
    "app/db/init_db.py",
    "app/notify/qq_notifier.py",
    "app/services/scheduler_service.py",
    "app/main.py",
    "app/sources/youtube_provider.py",
    "app/services/youtube_read_alert.py",
    "app/services/youtube_service.py",
    "app/bili/video_publisher.py",
    "app/web/youtube_routes.py",
    "app/web/templates/youtube.html",
    "app/web/templates/base.html",
    "scripts/youtube.py",
    "requirements.txt",
    "YOUTUBE_SETUP.md",
)


def main():
    output = ROOT / "deploy" / "youtube-update.tar.gz"
    output.parent.mkdir(exist_ok=True)
    for name in MANIFEST:
        path = ROOT / name
        if not path.is_file():
            raise FileNotFoundError(name)
        if name.endswith(".py"):
            ast.parse(path.read_text(encoding="utf-8-sig"), filename=name, feature_version=(3, 10))

    def portable(info):
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        info.mode = 0o644
        return info

    with tarfile.open(output, "w:gz") as archive:
        for name in MANIFEST:
            archive.add(ROOT / name, arcname=name, recursive=False, filter=portable)
    with tarfile.open(output, "r:gz") as archive:
        assert archive.getnames() == list(MANIFEST)
        assert all(member.isfile() and member.mode == 0o644 for member in archive.getmembers())
    print(f"Built {output}: {len(MANIFEST)} files, {output.stat().st_size} bytes; Python 3.10 syntax checked")


if __name__ == "__main__":
    main()
