# Health monitor (Day 16, P2)

`POST /api/v1/health-monitor` configures a loopback-only HTTP(S) GET check:

```json
{"url":"http://localhost:8000/health","interval_s":5,"timeout_s":1,"failure_threshold":3}
```

The check runs immediately and repeats at the configured interval. 2xx is
healthy; other responses and timeouts count as failures. `unhealthy` becomes
true at the consecutive-failure threshold and resets after a healthy response.
`GET` returns the latest status; `DELETE` stops monitoring. Redirects are not
followed, and external hosts, credentials, query strings, and fragments are
rejected. This monitor reports health only; automated snapshots are Day 17.
