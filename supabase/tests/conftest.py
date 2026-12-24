"""Runs the numbered SQL scripts on a throwaway database behind a real PostgREST,
the web layer Supabase uses, with roles and default grants set up like Supabase.

Needs a local Postgres superuser in TEST_ADMIN_DSN and the PostgREST binary in
POSTGREST_BIN. Never point TEST_ADMIN_DSN at the live database.
"""
import json
import os
import pathlib
import socket
import subprocess
import time
import uuid

import psycopg2
import pytest
import requests

SUPABASE_DIR = pathlib.Path(__file__).resolve().parents[1]
ADMIN_DSN = os.environ["TEST_ADMIN_DSN"]
POSTGREST_BIN = os.environ["POSTGREST_BIN"]

SUPABASE_LIKE_ROLES = """
do $$ begin
  if not exists (select from pg_roles where rolname = 'anon') then
    create role anon nologin;
    create role authenticated nologin;
    create role service_role nologin bypassrls;
    create role authenticator login noinherit password 'test';
    create role project_owner login password 'test' createrole;
    grant anon, authenticated, service_role to authenticator;
  end if;
end $$;
alter role anon set statement_timeout = '3s';
alter role authenticator set statement_timeout = '8s';
"""


def connect(dsn, **kw):
    conn = psycopg2.connect(dsn, **kw)
    conn.autocommit = True
    return conn


def run_script(cur, name):
    cur.execute((SUPABASE_DIR / name).read_text())


class Api:
    def __init__(self, url, cur):
        self.url, self.cur, self.key = url, cur, None

    def post(self, payload, key="", path="rpc/ingest_health"):
        headers = {"Content-Type": "application/json; charset=utf-8", "apikey": "sb_publishable_x"}
        key = self.key if key == "" else key
        if key is not None:
            headers["x-athletex-key"] = key
        body = payload if isinstance(payload, str) else json.dumps(payload)
        return requests.post(f"{self.url}/{path}", data=body.encode(), headers=headers, timeout=60)

    def rows(self, sql="select * from health.records order by start_time, key"):
        self.cur.execute(sql)
        names = [c[0] for c in self.cur.description]
        return [dict(zip(names, r)) for r in self.cur.fetchall()]


@pytest.fixture(scope="session")
def server():
    db = f"athletex_test_{uuid.uuid4().hex[:8]}"
    admin = connect(ADMIN_DSN)
    acur = admin.cursor()
    acur.execute(SUPABASE_LIKE_ROLES)
    acur.execute(f"create database {db} owner project_owner")
    info = admin.get_dsn_parameters()
    host, port = info["host"], info["port"]
    inside = connect(ADMIN_DSN, dbname=db)
    inside.cursor().execute("""
        grant usage on schema public to anon, authenticated, service_role;
        grant create on schema public to project_owner;
        alter default privileges for role project_owner in schema public
          grant all on functions to anon, authenticated, service_role;
        alter default privileges for role project_owner in schema public
          grant all on tables to anon, authenticated, service_role;
    """)
    owner = connect(f"host={host} port={port} dbname={db} user=project_owner password=test")
    cur = owner.cursor()
    run_script(cur, "01_heart_rate_collection.sql")

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        web_port = s.getsockname()[1]
    env = {
        **os.environ,
        "PGRST_DB_URI": f"postgresql://authenticator:test@{host}:{port}/{db}",
        "PGRST_DB_SCHEMAS": "public",
        "PGRST_DB_ANON_ROLE": "anon",
        "PGRST_SERVER_PORT": str(web_port),
        "PGRST_LOG_LEVEL": "crit",
    }
    proc = subprocess.Popen([POSTGREST_BIN], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{web_port}"
    for _ in range(100):
        try:
            if requests.get(url, timeout=1).ok:
                break
        except requests.ConnectionError:
            pass
        time.sleep(0.1)
    else:
        raise RuntimeError("PostgREST did not start")
    yield Api(url, cur)
    proc.terminate()
    proc.wait()
    owner.close()
    inside.close()
    acur.execute(f"drop database {db} with (force)")


@pytest.fixture
def api(server):
    server.cur.execute("truncate health.records")
    run_script(server.cur, "02_create_phone_key.sql")
    server.key = json.loads(server.cur.fetchone()[0])["x-athletex-key"]
    return server
