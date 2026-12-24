-- Heart rate collection: the phone posts readings to /rest/v1/rpc/ingest_health
-- and they are saved in health.records.
-- Safe to run again: it keeps saved readings and the phone key.

begin;

-- A private schema. The Data API only serves "public", so these tables are never on the web.
create schema if not exists health;
revoke all on schema health from public, anon, authenticated, service_role;

create table if not exists health.records (
  type                text        not null,
  key                 text        not null,
  start_time          timestamptz not null,
  value               jsonb       not null,  -- {"avg","min","max"} per minute, or {"bpm"} per reading
  zone_offset_seconds integer,               -- local time offset when it was measured
  source              text,                  -- app that recorded it
  hc_id               text,                  -- Health Connect record id
  sent_at             timestamptz not null,  -- when the phone built the payload
  received_at         timestamptz not null default now(),
  deleted_at          timestamptz,           -- set when the reading was deleted on the phone
  primary key (type, key)
);
create index if not exists records_type_time on health.records (type, start_time);
create index if not exists records_hc_id on health.records (type, hc_id);

-- One row: the SHA-256 hash of the phone's key. The key itself is never stored.
create table if not exists health.ingest_key (
  only_row   boolean     primary key default true check (only_row),
  key_hash   text        not null,
  created_at timestamptz not null default now()
);

alter table health.records    enable row level security;
alter table health.ingest_key enable row level security;
revoke all on all tables in schema health from public, anon, authenticated, service_role;

-- Text to time. Returns null instead of failing, and refuses times without a zone.
create or replace function health.to_time(t text) returns timestamptz
language plpgsql stable set search_path = '' as $$
begin
  if t ~ '^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:\d\d)$' then
    return t::timestamptz;
  end if;
  return null;
exception when others then
  return null;
end $$;

create or replace function health.is_bpm(v jsonb) returns boolean
language sql immutable set search_path = '' as $$
  select case when jsonb_typeof(v) = 'number' then v::numeric between 1 and 300 else false end
$$;

revoke all on all functions in schema health from public, anon, authenticated, service_role;

-- The single unnamed parameter makes the API pass the whole request body.
create or replace function public.ingest_health(jsonb) returns jsonb
language plpgsql volatile security definer
set search_path = ''
set statement_timeout = '50s'
as $$
declare
  body      alias for $1;
  given_key text := nullif(current_setting('request.headers', true), '')::jsonb ->> 'x-athletex-key';
  sent      timestamptz;
  readings  jsonb;
  removals  jsonb;
  n_deleted integer;
  n_saved   integer;
  n_skipped integer;
begin
  if given_key is null or not exists (
    select from health.ingest_key
    where key_hash = encode(sha256(convert_to(given_key, 'UTF8')), 'hex')
  ) then
    raise sqlstate 'PT401' using message = 'Wrong or missing x-athletex-key';
  end if;

  -- The app's Test button sends invented readings. Confirm the connection, save nothing.
  if body -> 'test' = 'true'::jsonb then
    return jsonb_build_object('ok', true, 'test', true, 'saved', 0);
  end if;

  sent := health.to_time(body ->> 'timestamp');
  if sent is null then
    raise sqlstate 'PT400' using message = 'Not a Health Connect payload: no valid timestamp';
  end if;
  sent := least(sent, clock_timestamp());  -- a fast phone clock must not block later updates

  readings := case when jsonb_typeof(body -> 'heart_rate') = 'array' then body -> 'heart_rate' else '[]' end;
  removals := case when jsonb_typeof(body -> 'deleted')    = 'array' then body -> 'deleted'    else '[]' end;

  -- Deletions first, so a replacement in the same payload stays visible.
  update health.records r
  set deleted_at = now(), sent_at = sent
  from (
    select distinct d ->> 'id' as id
    from jsonb_array_elements(removals) d
    where d ->> 'type' = 'heart_rate'
  ) gone
  where r.type = 'heart_rate' and r.hc_id = gone.id
    and r.deleted_at is null and r.sent_at <= sent;
  get diagnostics n_deleted = row_count;

  with parsed as materialized (
    select
      n,
      health.to_time(e ->> 'time') as start_time,
      case
        when e ?| array['avg', 'min', 'max'] then
          case when health.is_bpm(e -> 'avg') and health.is_bpm(e -> 'min') and health.is_bpm(e -> 'max')
            then jsonb_build_object('avg', e -> 'avg', 'min', e -> 'min', 'max', e -> 'max') end
        when health.is_bpm(e -> 'bpm') then jsonb_build_object('bpm', e -> 'bpm')
      end as value,
      e #>> '{metadata,id}'                        as hc_id,
      e #>> '{metadata,data_origin}'               as source,
      e #>  '{metadata,start_zone_offset_seconds}' as zone_offset
    from jsonb_array_elements(readings) with ordinality as x(e, n)
  ),
  usable as (
    select
      -- Many raw readings share one id, so they need id + time.
      -- A minute summary is identified by its minute.
      extract(epoch from start_time)::text
        || case when value ? 'bpm' and hc_id is not null then '|' || hc_id else '' end as key,
      *
    from parsed
    where value is not null and start_time < now() + interval '1 day'
  ),
  latest as (
    select distinct on (key) * from usable order by key, n desc
  ),
  saved as (
    insert into health.records as r
      (type, key, start_time, value, zone_offset_seconds, source, hc_id, sent_at)
    select 'heart_rate', key, start_time, value,
      case when jsonb_typeof(zone_offset) = 'number' and zone_offset::numeric between -64800 and 64800
        then zone_offset::numeric::integer end,
      source, hc_id, sent
    from latest
    order by key  -- same lock order every time, so two syncs cannot deadlock
    on conflict (type, key) do update set
      value = excluded.value, zone_offset_seconds = excluded.zone_offset_seconds,
      source = excluded.source, hc_id = excluded.hc_id,
      sent_at = excluded.sent_at, received_at = now(), deleted_at = null
    where r.sent_at <= excluded.sent_at  -- a late retry never replaces newer data
    returning 1
  )
  select (select count(*) from saved),
         (select count(*) from parsed) - (select count(*) from usable)
  into n_saved, n_skipped;

  return jsonb_build_object(
    'ok', true, 'saved', n_saved, 'skipped', n_skipped, 'deleted', n_deleted,
    'ignored', (
      select coalesce(jsonb_agg(k order by k), '[]')
      from jsonb_object_keys(body) k
      where k not in ('timestamp', 'app_version', 'timezone', 'test', 'heart_rate', 'deleted')
    ));
end $$;

revoke all on function public.ingest_health(jsonb) from public, authenticated, service_role;
grant execute on function public.ingest_health(jsonb) to anon;

commit;

-- Tell the Data API about the new function now.
notify pgrst, 'reload schema';
