import json
from datetime import datetime, timedelta, timezone

import pytest

NOW = datetime.now(timezone.utc).replace(microsecond=0)
IST = timezone(timedelta(hours=5, minutes=30))


def bucket(when, bpm=70, id="rec-1", **extra):
    """One-minute heart rate summary, as the phone app sends it by default."""
    return {"time": when.isoformat(), "avg": bpm, "min": bpm - 5, "max": bpm + 5, "bpm": bpm,
            "metadata": {"data_origin": "com.sec.android.app.shealth", "id": id,
                         "start_zone_offset_seconds": 19800, "end_zone_offset_seconds": 19800,
                         "device": {"model": "watch"}}, **extra}


def sample(when, bpm=70, id="rec-1"):
    """Single raw reading, sent when the app's resolution is set to Full."""
    return {"bpm": bpm, "time": when.isoformat(), "metadata": {"id": id}}


def payload(*heart_rate, sent=NOW, **extra):
    body = {"timestamp": sent.isoformat(), "app_version": "1.9.40", "timezone": "Asia/Kolkata", **extra}
    if heart_rate:
        body["heart_rate"] = list(heart_rate)
    return body


T = NOW.replace(second=0) - timedelta(hours=2)


# ---- who may write -------------------------------------------------------

@pytest.mark.parametrize("key", [None, "wrong"])
def test_missing_or_wrong_key_is_refused(api, key):
    r = api.post(payload(bucket(T)), key=key)
    assert r.status_code == 401
    assert api.rows() == []


def test_everything_is_refused_before_a_key_exists(api):
    api.cur.execute("delete from health.ingest_key")
    assert api.post(payload(bucket(T))).status_code == 401


def test_new_key_replaces_the_old_one(api):
    old = api.key
    api.cur.execute(open(__file__.replace("tests/test_heart_rate_collection.py", "02_create_phone_key.sql")).read())
    new = json.loads(api.cur.fetchone()[0])["x-athletex-key"]
    assert new != old and len(new) >= 64
    assert api.post(payload(bucket(T)), key=old).status_code == 401
    assert api.post(payload(bucket(T)), key=new).status_code == 200


def test_only_the_hash_of_the_key_is_stored(api):
    assert api.key not in str(api.rows("select * from health.ingest_key"))


@pytest.mark.parametrize("role", ["anon", "authenticated", "service_role"])
def test_api_roles_cannot_read_the_private_tables(api, role):
    got = api.rows(f"""select has_schema_privilege('{role}', 'health', 'usage') as s,
        has_table_privilege('{role}', 'health.records', 'select') as r,
        has_table_privilege('{role}', 'health.ingest_key', 'select') as k""")
    assert got == [{"s": False, "r": False, "k": False}]


def test_only_anon_may_call_the_function(api):
    got = api.rows("""select r, has_function_privilege(r, 'public.ingest_health(jsonb)', 'execute') as ok
        from unnest(array['anon','authenticated','service_role']) r""")
    assert {g["r"]: g["ok"] for g in got} == {"anon": True, "authenticated": False, "service_role": False}


# ---- saving readings -----------------------------------------------------

def test_minute_summary_is_saved(api):
    r = api.post(payload(bucket(T.astimezone(IST), 72)))
    assert r.status_code == 200
    assert r.json() == {"ok": True, "saved": 1, "skipped": 0, "deleted": 0, "ignored": []}
    [row] = api.rows()
    assert row["type"] == "heart_rate"
    assert row["start_time"] == T
    assert row["value"] == {"avg": 72, "min": 67, "max": 77}
    assert row["hc_id"] == "rec-1"
    assert row["source"] == "com.sec.android.app.shealth"
    assert row["zone_offset_seconds"] == 19800
    assert row["sent_at"] == NOW


def test_test_button_data_is_not_saved(api):
    r = api.post(payload(sample(T), test=True))
    assert r.status_code == 200
    assert r.json()["test"] is True
    assert api.rows() == []


def test_test_button_with_wrong_key_still_fails(api):
    assert api.post(payload(sample(T), test=True), key="wrong").status_code == 401


def test_resending_does_not_duplicate(api):
    for _ in range(2):
        api.post(payload(bucket(T), bucket(T + timedelta(minutes=1))))
    assert len(api.rows()) == 2


def test_raw_samples_sharing_an_id_are_all_kept(api):
    api.post(payload(*[sample(T + timedelta(seconds=s), 60 + s) for s in range(5)]))
    assert [r["value"] for r in api.rows()] == [{"bpm": 60 + s} for s in range(5)]


def test_duplicates_inside_one_payload_keep_the_last(api):
    r = api.post(payload(bucket(T, 70), bucket(T, 90)))
    assert r.status_code == 200
    assert [row["value"]["avg"] for row in api.rows()] == [90]


def test_same_minute_written_in_two_time_zones_is_one_row(api):
    api.post(payload(bucket(T)))
    api.post(payload(bucket(T.astimezone(IST), 80)))
    assert [row["value"]["avg"] for row in api.rows()] == [80]


def test_newer_payload_updates_a_reading(api):
    api.post(payload(bucket(T, 70), sent=NOW - timedelta(minutes=15)))
    api.post(payload(bucket(T, 75, id="rec-2"), sent=NOW))
    [row] = api.rows()
    assert (row["value"]["avg"], row["hc_id"]) == (75, "rec-2")


def test_late_retry_does_not_overwrite_a_newer_reading(api):
    api.post(payload(bucket(T, 75), sent=NOW))
    r = api.post(payload(bucket(T, 70), sent=NOW - timedelta(minutes=15)))
    assert r.json()["saved"] == 0
    assert [row["value"]["avg"] for row in api.rows()] == [75]


def test_phone_clock_ahead_does_not_block_later_updates(api):
    api.post(payload(bucket(T, 70), sent=NOW + timedelta(days=30)))
    later = datetime.now(timezone.utc) + timedelta(seconds=5)
    api.post(payload(bucket(T, 75), sent=later))
    assert [row["value"]["avg"] for row in api.rows()] == [75]


# ---- bad or unexpected input: must never block the phone's queue ---------

@pytest.mark.parametrize("bad", [
    {"avg": 70, "min": 60, "max": 80},
    {"time": "yesterday", "bpm": 70},
    {"time": "2026-13-45T00:00:00Z", "bpm": 70},
    {"time": "2026-12-01T10:00:00", "bpm": 70},
    {"time": (NOW + timedelta(days=3)).isoformat(), "bpm": 70},
    {"time": T.isoformat()},
    {"time": T.isoformat(), "bpm": "70"},
    {"time": T.isoformat(), "bpm": 0},
    {"time": T.isoformat(), "avg": 70, "bpm": 70},
    "text", None, 5,
])
def test_unusable_reading_is_skipped_and_the_rest_saved(api, bad):
    r = api.post(payload(bad, bucket(T + timedelta(minutes=5))))
    assert r.status_code == 200
    assert (r.json()["saved"], r.json()["skipped"]) == (1, 1)
    assert len(api.rows()) == 1


def test_reading_without_metadata_is_saved(api):
    api.post(payload({"time": T.isoformat(), "bpm": 70}))
    [row] = api.rows()
    assert (row["hc_id"], row["source"], row["zone_offset_seconds"]) == (None, None, None)


def test_other_data_types_are_ignored_and_named(api):
    r = api.post(payload(bucket(T), steps=[{"count": 5}]))
    assert r.json()["ignored"] == ["steps"]
    assert len(api.rows()) == 1


def test_payload_without_heart_rate_is_fine(api):
    assert api.post(payload()).json()["saved"] == 0


@pytest.mark.parametrize("body", ["[]", "5", "null", "{}", '{"timestamp": "soon"}'])
def test_body_that_is_not_a_phone_payload_is_a_400(api, body):
    assert api.post(body).status_code == 400


def test_heart_rate_that_is_not_a_list_saves_nothing(api):
    r = api.post(payload(heart_rate={"a": 1}))
    assert r.status_code == 200 and r.json()["saved"] == 0


# ---- deletions -----------------------------------------------------------

def test_deleted_reading_is_marked_not_erased(api):
    api.post(payload(bucket(T), bucket(T + timedelta(minutes=1), id="rec-2"), sent=NOW - timedelta(minutes=15)))
    r = api.post(payload(deleted=[{"type": "heart_rate", "id": "rec-1"}]))
    assert r.json()["deleted"] == 1
    assert [row["deleted_at"] is None for row in api.rows()] == [False, True]


def test_deletion_of_another_type_changes_nothing(api):
    api.post(payload(bucket(T)))
    api.post(payload(deleted=[{"type": "steps", "id": "rec-1"}, "junk", None]))
    assert api.rows()[0]["deleted_at"] is None


def test_replacement_in_the_same_payload_survives_the_deletion(api):
    api.post(payload(bucket(T, 70), sent=NOW - timedelta(minutes=15)))
    api.post(payload(bucket(T, 75, id="rec-2"), deleted=[{"type": "heart_rate", "id": "rec-1"}]))
    [row] = api.rows()
    assert row["value"]["avg"] == 75 and row["deleted_at"] is None


def test_late_retry_does_not_bring_back_a_deleted_reading(api):
    old = payload(bucket(T), sent=NOW - timedelta(minutes=15))
    api.post(old)
    api.post(payload(deleted=[{"type": "heart_rate", "id": "rec-1"}]))
    api.post(old)
    assert api.rows()[0]["deleted_at"] is not None


# ---- size and re-running -------------------------------------------------

def test_largest_payload_the_app_sends(api):
    rows = [bucket(T - timedelta(minutes=i), 60 + i % 60, id=f"r{i}") for i in range(25000)]
    r = api.post(payload(*rows))
    assert r.status_code == 200, r.text
    assert r.json()["saved"] == 25000


def test_slow_save_is_not_cut_off_at_the_3_second_api_limit(api):
    api.cur.execute("""create function health.slow() returns trigger language plpgsql as
        $f$ begin perform pg_sleep(4); return new; end $f$;
        create trigger slow before insert on health.records for each row execute function health.slow()""")
    try:
        assert api.post(payload(bucket(T))).status_code == 200
    finally:
        api.cur.execute("drop trigger slow on health.records; drop function health.slow()")


def test_running_the_setup_script_again_keeps_data_and_key(api):
    api.post(payload(bucket(T)))
    api.cur.execute(open(__file__.replace("tests/test_heart_rate_collection.py", "01_heart_rate_collection.sql")).read())
    assert len(api.rows()) == 1
    assert api.post(payload(bucket(T + timedelta(minutes=1)))).status_code == 200
