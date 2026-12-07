"""Verify that adding YouTube support preserves the existing X pipeline data."""
import importlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from sqlmodel import Session, SQLModel, create_engine

from app.db.models import Idol, PublishJob, Setting, Tweet


class MigrationTests(unittest.TestCase):
    def test_existing_rows_and_settings_survive_initialization(self):
        with tempfile.TemporaryDirectory(prefix="youtube-migration-") as directory:
            target = Path(directory) / "legacy.db"
            engine = create_engine("sqlite:///" + target.as_posix())
            module = importlib.import_module("app.db.init_db")
            try:
                legacy_models = (Idol, Tweet, PublishJob, Setting)
                SQLModel.metadata.create_all(engine, tables=[model.__table__ for model in legacy_models])
                with Session(engine) as session:
                    session.add_all([
                        Idol(id=1, name="Example artist", x_username="example_artist"),
                        Tweet(id=1, tweet_id="123", idol_id=1, original_text="Example post",
                              tweet_url="https://x.com/example_artist/status/123"),
                        PublishJob(id=1, tweet_id="123", tweet_db_id=1, content="Example draft"),
                        Setting(id=1, key="auto_publish_enabled", value="true"),
                    ])
                    session.commit()
                tables = [model.__table__.name for model in legacy_models]
                with closing(sqlite3.connect(target)) as db:
                    before = {table: db.execute(f'SELECT * FROM "{table}"').fetchall() for table in tables}
                with patch.object(module, "engine", engine):
                    module.init_db()
                    module.init_db()  # Repeated startup must be harmless.
                with closing(sqlite3.connect(target)) as copy:
                    for table, rows in before.items():
                        after = copy.execute(f'SELECT * FROM "{table}"').fetchall()
                        if table == "setting":
                            old_keys = {row[1] for row in rows}
                            after = [row for row in after if row[1] in old_keys]
                        self.assertEqual(after, rows, table)
                    self.assertEqual(copy.execute("SELECT COUNT(*) FROM youtubevideo").fetchone()[0], 0)
                    self.assertEqual(copy.execute("SELECT COUNT(*) FROM youtubemonitor").fetchone()[0], 0)
                    values = dict(copy.execute("SELECT key,value FROM setting WHERE key LIKE 'youtube_%'"))
                    self.assertEqual(values["youtube_enabled"], "false")
                    self.assertEqual(values["youtube_auto_publish_enabled"], "false")
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
