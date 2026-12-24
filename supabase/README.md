# Automatic heart rate collection

Galaxy Watch → Samsung Health → Health Connect → [HC Webhook](https://github.com/mcnaveen/health-connect-webhook) → Supabase

The phone posts new readings every 15 minutes to a database function. No server, laptop or manual export is involved.

## Scripts

Run them in the Supabase SQL editor, in order.

| Script | What it does | Run again? |
| --- | --- | --- |
| `01_heart_rate_collection.sql` | Creates the private `health` schema and the `ingest_health` function | Safe, keeps data and key |
| `02_create_phone_key.sql` | Makes the phone's secret key and shows it once | Replaces the key, so the phone needs the new one |

## Installing HC Webhook

The Play Store version is paid. The developer publishes free beta builds of the same app on GitHub:

1. On the phone, download `app-foss-release.apk` from the [latest release](https://github.com/mcnaveen/health-connect-webhook/releases/latest).
2. Open it and allow the browser to install unknown apps. Turn that permission off again afterwards.
3. If Samsung blocks the install, turn off Auto Blocker under Settings > Security and privacy, install, then turn it back on.

This build does not update through the Play Store. Both builds have the same settings screens.

## Phone settings (HC Webhook)

| Setting | Value |
| --- | --- |
| Webhook URL | `https://<project>.supabase.co/rest/v1/rpc/ingest_health` |
| Header `apikey` | Supabase publishable key |
| Header `x-athletex-key` | Key shown by script 02 |
| Delivery format | JSON |
| What to sync | Heart Rate only, resolution 1 min |
| When to sync | Interval, 15 minutes |

Never commit either key.

## Check that readings arrive

```sql
select count(*)                                         as readings,
       max(start_time)  at time zone 'Asia/Kolkata'     as newest_reading,
       max(received_at) at time zone 'Asia/Kolkata'     as last_received
from health.records
where type = 'heart_rate' and deleted_at is null;
```

## How it behaves

- A missing or wrong key gets a 401 and nothing is saved. Only the key's SHA-256 hash is stored.
- The app's Test button sends invented readings. They are confirmed but never saved.
- Readings sent twice are stored once, and a late retry never replaces newer data.
- Unusable readings are skipped and counted in the reply, so one bad reading cannot block the rest.
- Readings deleted on the phone are marked with `deleted_at`, not erased.
- Other data types are ignored until they are added here.
- Health Connect does not receive stress, HRV or resting heart rate from Samsung Health.

## Tests

They need a local Postgres and the [PostgREST](https://github.com/PostgREST/postgrest/releases) binary, and create and drop their own database.

```sh
pip install -r supabase/tests/requirements.txt
TEST_ADMIN_DSN="host=127.0.0.1 user=postgres password=... dbname=postgres" \
POSTGREST_BIN=/path/to/postgrest pytest supabase/tests
```
