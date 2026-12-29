# Live profile WebSocket contract (v1)

Endpoint: `/api/v1/captures/{capture_id}/stream?view=thread|task`.
`view` defaults to `thread`. `capture_id` is the 32-character lowercase
hexadecimal ID used by capture artifacts.

The server sends full profile snapshots every two seconds as JSON:

```json
{"type":"profile","sequence":1,"capture_id":"<32-char-id>","view":"thread","profile":{"name":"root","value":12,"children":[]}}
```

After capture completion, cancellation, or failure, the server sends one final
message with the next sequence number. The example abbreviates `summary`; the
actual message carries the full existing `CaptureSummary` object:

```json
{"type":"summary","sequence":2,"capture_id":"<32-char-id>","summary":{"status":"completed"}}
```

Sequence numbers start at 1 and increase for each connection. Profile messages
carry complete snapshots, not deltas. Invalid IDs/views close with WebSocket
policy code 1008; an unavailable capture-stream provider closes with 1013;
unexpected stream errors close with 1011. The server does not expose exception
details. Clients can reconnect and fetch the current profile through HTTP.

`tachyonpulse.api.app.create_app(provider)` accepts a provider that yields typed
`ProfileUpdate` and `CaptureFinished` events. The Day 11 endpoint and wire
contract are in place; the capture lifecycle must supply that provider. Bounded
subscriber queues, reconnect behavior, and two-second snapshot production are
Day 12 integration work.
