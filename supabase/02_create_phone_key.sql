-- Makes a new secret key for the phone and shows it once. Only its hash is saved.
-- Running this again replaces the key, and the phone needs the new one.

with new_key as materialized (
  select replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', '') as k
),
saved as (
  insert into health.ingest_key (key_hash)
  select encode(sha256(convert_to(k, 'UTF8')), 'hex') from new_key
  on conflict (only_row) do update set key_hash = excluded.key_hash, created_at = now()
  returning 1
)
select jsonb_build_object('x-athletex-key', k)::text as copy_this_into_hc_webhook
from new_key, saved;
