# Capacity monitoring

Africa ScholarBridge includes optional capacity monitoring for the web application.

It tracks CPU, memory, disk usage, request volume, HTTP errors, response latency, concurrent requests, database latency, and recently active signed-in users. Values that cannot be measured reliably are shown as unavailable rather than estimated.

## Configuration

All settings are optional. See `.env.example` for supported environment variables, including alert thresholds, sample interval, monitoring enablement and alert email settings. Outgoing alerts use the configured `MAIL_*` settings.

## Interpreting the metrics

- Recently active users are signed-in accounts seen during the configured window, not simultaneous visitors.
- Request latency and error rates become more meaningful with sufficient traffic.
- SQLite permits limited concurrent writes; consider PostgreSQL as usage grows.
- Upload storage should be monitored separately from database size.

Monitoring failures are designed not to take down the website. Check application logs and the hosting provider's metrics when a warning appears.
