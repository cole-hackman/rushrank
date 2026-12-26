"""The e2e scripts only ever run against a local, disposable database."""

import os
import pathlib
import subprocess
import sys

import pytest

E2E = pathlib.Path(__file__).resolve().parents[2] / "e2e"

# Scripts that only read pages. Everything else has to call the guard.
READ_ONLY = {"smoke.mjs", "visual.mjs", "probe-contrast.mjs"}

# Nothing listens on port 1, so a regression fails to connect instead of writing.
CLOSED = "postgresql://nobody@127.0.0.1:1/rushrank_e2e"


SCRIPTS = ["seed.py", "fixtures.py", "guard.py"]

REFUSED = [
    ("postgresql://u@db.example.invalid:5432/rushrank_e2e", "is not local"),
    ("postgresql://u@127.0.0.1:1/rushrank", "does not end in"),
    ("postgresql:///rushrank_e2e?host=db.example.invalid", "query string"),
]


def _start(script, **env):
    base = {k: v for k, v in os.environ.items() if not k.startswith(("PG", "E2E_")) and k != "DATABASE_URL"}
    return subprocess.Popen(
        [sys.executable, str(E2E / script)],
        env={**base, "SUPABASE_JWT_SECRET": "unit-test", **env},
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


@pytest.fixture(scope="module")
def runs():
    """Every case below, each in its own interpreter, all started at once.

    One after another they were most of the unit suite's run time. Side by
    side they take about as long as one.
    """
    started = {}
    for script in SCRIPTS:
        started[script, "DATABASE_URL only"] = _start(script, DATABASE_URL=CLOSED)
        for url, _ in REFUSED:
            started[script, url] = _start(script, E2E_DATABASE_URL=url)
    started["guard.py", "PGHOST"] = _start(
        "guard.py", E2E_DATABASE_URL="postgresql:///rushrank_e2e", PGHOST="db.example.invalid"
    )
    try:
        return {
            case: (proc.returncode, stderr)
            for case, proc in started.items()
            for _, stderr in [proc.communicate(timeout=120)]
        }
    finally:
        for proc in started.values():
            if proc.poll() is None:
                proc.kill()


@pytest.mark.parametrize("script", SCRIPTS)
def test_database_url_is_not_a_fallback(runs, script):
    returncode, stderr = runs[script, "DATABASE_URL only"]
    assert returncode == 2
    assert "E2E_DATABASE_URL is not set" in stderr


@pytest.mark.parametrize("script", SCRIPTS)
@pytest.mark.parametrize("url,reason", REFUSED)
def test_non_local_targets_are_refused(runs, script, url, reason):
    returncode, stderr = runs[script, url]
    assert returncode == 2
    assert reason in stderr


def test_empty_host_does_not_follow_pghost(runs):
    returncode, stderr = runs["guard.py", "PGHOST"]
    assert returncode == 2
    assert "PGHOST" in stderr


def test_every_writing_script_calls_the_guard():
    missing = [
        p.name for p in sorted(E2E.glob("*.mjs"))
        if p.name != "guard.mjs" and p.name not in READ_ONLY
        and "\nawait guard();" not in p.read_text()
    ]
    assert missing == []
