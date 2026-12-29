"""GitHub silently refuses to start a workflow whose file does not parse: one
lost '#' meant no session at all on 2026-12-21."""
import pathlib

import pytest
import yaml

FILES = sorted((pathlib.Path(__file__).parent.parent / ".github" / "workflows").glob("*.yml"))


def load(path):
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    return doc, doc.get("on", doc.get(True))      # YAML 1.1 reads `on` as True


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_every_workflow_file_parses_and_has_jobs(path):
    doc, on = load(path)
    assert on and doc["jobs"]
    assert all(job.get("steps") for job in doc["jobs"].values())


@pytest.mark.parametrize("name", ["trading-session.yml", "flatten.yml"])
def test_cron_job_org_can_start_the_trading_workflows(name):
    path = next(p for p in FILES if p.name == name)
    _, on = load(path)
    assert "workflow_dispatch" in on


def test_the_last_job_always_sells_before_it_goes_offline():
    """Even when the trading step crashed or the run was cancelled."""
    path = next(p for p in FILES if p.name == "trading-session.yml")
    doc, _ = load(path)
    steps = doc["jobs"]["afternoon"]["steps"]
    sell = [i for i, x in enumerate(steps) if "--sell-now" in x.get("run", "")]
    trade = [i for i, x in enumerate(steps) if "--until" in x.get("run", "")]
    assert len(sell) == 1 and sell[0] > trade[0]
    assert steps[sell[0]]["if"] == "always()"
    assert set(steps[sell[0]]["env"]) == {"ALPACA_KEY", "ALPACA_SECRET"}
