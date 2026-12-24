"""Decides whether a visitor sees the sample data or the owner's real data.

Everyone starts on the sample data. Entering APP_PASSWORD, set on the server,
unlocks the real data for that browser session only. If APP_PASSWORD is missing
or too short, the real data cannot be unlocked at all.
"""
import hmac
import os
import threading
import time
from collections import deque

import streamlit as st
from dotenv import load_dotenv

MIN_PASSWORD_LENGTH = 12
MAX_FAILURES = 10
FAILURE_WINDOW_SECONDS = 300

UNLOCKED_KEY = "real_data_unlocked"


class FailureLimiter:
    """Counts wrong passwords from all visitors, since a new tab is a new session."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._failures = deque()
        self._lock = threading.Lock()

    def blocked(self):
        with self._lock:
            cutoff = self._clock() - FAILURE_WINDOW_SECONDS
            while self._failures and self._failures[0] <= cutoff:
                self._failures.popleft()
            return len(self._failures) >= MAX_FAILURES

    def record_failure(self):
        with self._lock:
            self._failures.append(self._clock())


@st.cache_resource
def _limiter():
    return FailureLimiter()


def _configured_password():
    load_dotenv()
    password = (os.getenv("APP_PASSWORD") or "").strip()
    return password if len(password) >= MIN_PASSWORD_LENGTH else None


def password_matches(attempt):
    expected = _configured_password()
    if expected is None:
        return False
    return hmac.compare_digest(attempt.strip().encode(), expected.encode())


def is_unlocked():
    return _configured_password() is not None and st.session_state.get(UNLOCKED_KEY) is True


def _switch(unlocked):
    # Filtered tables, charts and chat messages live in the session, so clear
    # everything when moving between sample and real data.
    st.session_state.clear()
    if unlocked:
        st.session_state[UNLOCKED_KEY] = True
    st.rerun()


def _unlock_form():
    if _configured_password() is None:
        st.info("Real data is locked. No password of at least "
                f"{MIN_PASSWORD_LENGTH} characters is set on the server.")
        return
    with st.form("unlock", border=False):
        attempt = st.text_input("Password", type="password", autocomplete="current-password")
        submitted = st.form_submit_button("Show real data")
    if not submitted:
        return
    if _limiter().blocked():
        st.error("Too many wrong passwords. Try again in 5 minutes.")
    elif password_matches(attempt):
        _switch(unlocked=True)
    else:
        _limiter().record_failure()
        st.error("Wrong password.")


def show_access_bar(unlocked):
    """Label the page as sample or real data, with the control to switch."""
    with st.container(key="access_bar", horizontal=True, vertical_alignment="center",
                      horizontal_alignment="distribute"):
        if unlocked:
            st.markdown("🔓 **Real data**", width="content")
            if st.button("Lock"):
                _switch(unlocked=False)
        else:
            st.markdown("🧪 **Sample data**, invented", width="content")
            with st.popover("Owner"):
                _unlock_form()
