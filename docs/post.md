A cron expression can be valid and still never run. `0 0 30 2 *` means "midnight on February 30th".

I built a small Cron-as-a-Service in Django. You register an HTTP job (URL, method, headers, body, cron expression, timezone) through a REST API. Celery Beat calls it on schedule. Failed calls are retried with exponential backoff, every attempt is stored in the history, and you get an email or webhook alert when a job keeps failing.

The interesting part was validation. I did not write my own cron parser. Expressions go through Celery's own `crontab`, so the service accepts exactly what Beat will run. On top of that, the API looks for the next run time, up to five years ahead so leap days count. If it finds none, the job is rejected. Feb 30 fails at create time, not by quietly never running.

Other details:
- Each job has its own Beat PeriodicTask, so edits and pauses work without restarting Beat
- One alert after N failed runs in a row, then one recovery alert, so no spam
- An SSRF guard blocks job URLs that point to private addresses

#Django #Python #Celery #BackendEngineering #DistributedSystems
