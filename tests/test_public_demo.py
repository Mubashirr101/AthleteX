"""Checks that visitors only ever get sample data.

Run from the repo root: python -m pytest tests
"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest
import sqlalchemy
import streamlit as st
import streamlit_navigation_bar
import supabase
from streamlit.testing.v1 import AppTest

APP_DIR = Path(__file__).resolve().parents[1] / "streamlit_app"
sys.path.insert(0, str(APP_DIR))

import access  # noqa: E402
from sample_data import DAYS, SampleData  # noqa: E402

PASSWORD = "correct horse battery"
REAL_STEPS = 98765
TODAY = date(2026, 1, 7)


class RealBackend:
    """Stands in for the real database and records every attempt to use it."""

    def __init__(self):
        self.calls = []

    def connect(self, *args, **kwargs):
        self.calls.append("connect")
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read_sql(self, query, conn):
        self.calls.append("query")
        table = str(query).split(" FROM ")[1]
        columns = str(query).split("SELECT ")[1].split(" FROM ")[0].split(",")
        rows = SampleData(date.today()).table(table, columns)
        if table == "step_daily_trend":
            rows["count"] = REAL_STEPS
        return rows


@pytest.fixture
def backend(monkeypatch):
    fake = RealBackend()
    monkeypatch.setattr(sqlalchemy, "create_engine", fake.connect)
    monkeypatch.setattr(supabase, "create_client", fake.connect)
    monkeypatch.setattr(pd, "read_sql", fake.read_sql)
    monkeypatch.setattr(access, "load_dotenv", lambda: None)
    monkeypatch.setenv("password", "db-password-not-for-login")
    monkeypatch.setenv("google_ai_studio_key", "test")
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    st.cache_resource.clear()
    st.cache_data.clear()
    yield fake
    st.cache_resource.clear()
    st.cache_data.clear()


def open_app(monkeypatch, page="Home"):
    monkeypatch.setattr(streamlit_navigation_bar, "st_navbar", lambda *a, **k: page)
    app = AppTest.from_file(str(APP_DIR / "app.py"), default_timeout=120).run()
    assert not app.exception
    return app


def page_text(app):
    return " ".join(str(e.value) for e in [*app.markdown, *app.metric, *app.info, *app.error])


def sign_in(app, password):
    app.text_input[0].set_value(password)
    next(b for b in app.button if b.label == "Show real data").click()
    return app.run()


@pytest.mark.parametrize("page", ["Home", "Dashboard", "Activity", "Coach"])
def test_visitor_never_reaches_the_database(backend, monkeypatch, page):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = open_app(monkeypatch, page)
    assert "Sample data" in page_text(app)
    assert backend.calls == []


@pytest.mark.parametrize("value", [None, "", "   ", "short"])
def test_missing_or_short_password_keeps_real_data_locked(backend, monkeypatch, value):
    if value is not None:
        monkeypatch.setenv("APP_PASSWORD", value)
    app = open_app(monkeypatch)
    assert "Real data is locked" in page_text(app)
    assert not app.text_input
    assert not access.password_matches(value or "")
    app.session_state[access.UNLOCKED_KEY] = True
    app.run()
    assert "Sample data" in page_text(app)
    assert backend.calls == []


@pytest.mark.parametrize("attempt", ["", "wrong", "db-password-not-for-login", PASSWORD.upper()])
def test_wrong_password_shows_nothing_real(backend, monkeypatch, attempt):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = sign_in(open_app(monkeypatch), attempt)
    assert "Wrong password" in page_text(app)
    assert backend.calls == []


def test_owner_sees_real_data_and_other_visitors_still_do_not(backend, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    owner = sign_in(open_app(monkeypatch), PASSWORD)
    assert not owner.exception
    assert "Real data" in page_text(owner)
    assert str(REAL_STEPS) in page_text(owner)
    assert "Sample data" not in page_text(owner)

    # The real tables are now in the shared cache. A new visitor must not get them.
    visitor = open_app(monkeypatch)
    assert "Sample data" in page_text(visitor)
    assert str(REAL_STEPS) not in page_text(visitor)

    next(b for b in owner.button if b.label == "Lock").click()
    owner.run()
    assert "Sample data" in page_text(owner)
    assert str(REAL_STEPS) not in page_text(owner)


def test_unlocking_and_locking_clear_the_session(backend, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = open_app(monkeypatch)
    app.session_state["messages"] = [{"role": "user", "content": "from sample mode"}]
    app = sign_in(app, PASSWORD)
    assert "messages" not in app.session_state
    app.session_state["messages"] = [{"role": "user", "content": "private question"}]
    next(b for b in app.button if b.label == "Lock").click()
    app.run()
    assert "messages" not in app.session_state


def test_repeated_wrong_passwords_are_blocked_across_sessions(backend, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    for _ in range(access.MAX_FAILURES):
        access._limiter().record_failure()
    app = sign_in(open_app(monkeypatch), PASSWORD)
    assert "Too many wrong passwords" in page_text(app)
    assert backend.calls == []


def test_limiter_recovers_after_the_window():
    now = [0]
    limiter = access.FailureLimiter(clock=lambda: now[0])
    for _ in range(access.MAX_FAILURES):
        limiter.record_failure()
    assert limiter.blocked()
    now[0] = access.FAILURE_WINDOW_SECONDS
    assert not limiter.blocked()


def test_coach_does_not_log_health_data():
    source = (APP_DIR / "pages" / "coach.py").read_text()
    assert "print(jsoned_data)" not in source
    assert "print(st.session_state" not in source


def test_sample_numbers_agree_with_each_other():
    sample = SampleData(TODAY)
    hourly = sample.table("tracker_heart_rate", [
        "heart_rate_start_time", "heart_rate_heart_rate", "heart_rate_binning_data"])
    assert len(hourly) == DAYS * 24
    row = hourly.iloc[-6]
    minutes = json.loads(sample.storage.from_("json-bucket").download(
        f"any/{row['heart_rate_binning_data']}"))
    assert len(minutes) == 60
    assert round(sum(m["heart_rate"] for m in minutes) / 60) == pytest.approx(
        row["heart_rate_heart_rate"], abs=1)
    assert pd.to_datetime(minutes[0]["start_time"], unit="ms") == row["heart_rate_start_time"]

    steps = sample.table("tracker_pedometer_step_count", ["step_count_start_time", "step_count_count"])
    daily = sample.table("step_daily_trend", ["count"])
    assert steps["step_count_count"].sum() == daily["count"].sum()


def test_a_day_keeps_its_numbers_as_time_passes():
    columns = ["score"]
    first = SampleData(TODAY).table("stress", columns)["score"].tolist()
    next_day = SampleData(TODAY + timedelta(days=1)).table("stress", columns)["score"].tolist()
    assert first[24:] == next_day[:-24]


def test_visitor_pages_open_on_dates_that_have_data(backend, monkeypatch):
    activity = open_app(monkeypatch, "Activity")
    assert not [w for w in activity.warning if "found for" in w.value]
    assert [s for s in activity.success if "TCX" in s.value]
    dashboard = open_app(monkeypatch, "Dashboard")
    assert not [i for i in dashboard.info if "Please select" in i.value]
