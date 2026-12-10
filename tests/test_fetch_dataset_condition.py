"""scripts/fetch_dataset_condition.py: a free metadata call with the key from the environment only. A fake client
stands in for Databento; the package itself is not needed."""
from __future__ import annotations

import datetime as dt
import json

from scripts import fetch_dataset_condition as condition

ARGS = ["--start", "2025-09-01", "--end", "2025-09-30"]


class FakeClient:
    def __init__(self):
        self.asked: list[dict] = []
        self.metadata = self

    def get_dataset_condition(self, **query):
        self.asked.append(query)
        return [{"date": "2025-09-16", "condition": "available", "last_modified_date": "2025-09-17"},
                {"date": "2025-09-17", "condition": "degraded", "last_modified_date": "2025-09-18"}]


def test_without_a_key_nothing_is_asked(monkeypatch, tmp_path):
    monkeypatch.delenv(condition.KEY_ENV, raising=False)
    client = FakeClient()
    assert condition.main([*ARGS, "--out", str(tmp_path / "c.json")], client=client) == 2
    assert client.asked == [] and not (tmp_path / "c.json").exists()


def test_the_days_are_saved_and_the_degraded_ones_printed(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv(condition.KEY_ENV, "not-a-real-key")
    client = FakeClient()
    out = tmp_path / "c.json"
    assert condition.main([*ARGS, "--out", str(out)], client=client) == 0
    assert client.asked == [{"dataset": "GLBX.MDP3", "start_date": dt.date(2025, 9, 1), "end_date": dt.date(2025, 9, 30)}]
    assert [d["date"] for d in json.loads(out.read_text())["days"]] == ["2025-09-16", "2025-09-17"]
    printed = capsys.readouterr().out
    assert "2025-09-17  Wed  degraded" in printed and "not-a-real-key" not in printed
