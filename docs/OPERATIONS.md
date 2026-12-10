# Operations and configuration

## Authentication and alerts

Authenticator sign-in is off by default in private local development. See Authenticator.txt for verified server-console enrollment. Production requires TOTP and fails closed without a valid secret. Email is not used for authentication. Old sessions are invalidated on enrollment.

Email is only for alerts. Set `MM_EMAIL_ADDRESS`, `MM_EMAIL_APP_PASSWORD` and `MM_ADMIN_EMAILS` privately, then use Admin > Alerts to enable or disable email service and delivery. Email failure does not delete the alert. Clear one alert or all alerts; operational logs are separate. Do not include personal details in submitted problem reports. Default email off. Secondary cloud backup remains deferred and disabled.

## Schedule

The fixed monthly refresh day is configurable from 1 through 28 and defaults to day 20 at 00:00 UTC. Comprehensive automated testing defaults to Sunday at 00:00 UTC, independently of startup. The UTC times are provisional administrative defaults, not a team-selected date/time. The worker catches up a missed scheduled run after startup readiness; training is triggered only by new verified observations. Each source is checked independently.

Normal startup runs critical operational checks; the weekly runner and manual full tests use the separate disposable MySQL test schema. Manual `python start.py --test-only` honors `MM_TEST_MODE=full` or `critical` (legacy manual group/rotation modes are retained for diagnostic compatibility). Coverage enforcement and full requirements acceptance flags may be enabled for explicit checks. Runtime logs: `runtime/quality`. Do not bypass mandatory tests. The weekly runner does not launch a second web server. In-app alerts are recorded when test runs fail. Independent monitoring is needed for complete host outages.

## Backups and models

Primary backups are in `runtime/backups`. A failed primary backup blocks replacement of source data; normal reads retain previously verified data. Recovery archives beginning `rebuild-` are preserved. Keep independent restore-tested backups. Cleanup never deletes `.env`, raw data, model weights or recovery history. Five-output automatic training uses `MM_FORECAST_PROTOCOL=five`; legacy checkpoints are not compatible with it. Only tested, approved forecasts are used. Public Model & data shows the model's measured accuracy and stored historical coverage; it is not an independent uptime monitor. Hosted TLS and cloud backup setup remain unverified.
