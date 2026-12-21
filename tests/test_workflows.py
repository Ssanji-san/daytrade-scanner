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
