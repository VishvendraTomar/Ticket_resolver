"""Who may work on a version, and when the stalled-work check may touch it (runs.md #1, #7–#9).

`pipeline_run_id` set:  a worker holds the version until `pipeline_lease_until`, and renews it.
`pipeline_run_id` NULL: it waits for a worker; leave it alone until `pipeline_lease_until`.
In both cases, unfinished work past that time is stalled.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

LEASE = timedelta(minutes=2)
HEARTBEAT_SECONDS = 30.0  # several chances to renew before the lease runs out
PICKUP = timedelta(minutes=10)  # how long a queued version may wait before we queue it again
RETRY_MARGIN = timedelta(minutes=1)  # on top of a planned retry's delay


def pickup_deadline(delay_seconds: float | None = None) -> datetime:
    wait = PICKUP if delay_seconds is None else timedelta(seconds=delay_seconds) + RETRY_MARGIN
    return datetime.now(UTC) + wait
