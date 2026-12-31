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
`ProfileUpdate` and `CaptureFinished` events. `ProfileStreamHub` implements that
provider (`create_app(stream_hub=hub)`): it keeps one latest snapshot per view,
uses bounded latest-only subscriber queues, and replays the latest snapshot to
new connections. `hub.finish(summary)` stops pollers and sends the latest
snapshot followed by the terminal summary.

Snapshot reader failures emit a sanitized, retryable `error` event and polling
continues. A successful later snapshot clears the error; reconnecting clients
then receive the latest profile. Internal exception text is never sent.

`hub.start_polling(capture_id, view, reader)` calls the sync or async snapshot
reader immediately and then every two seconds. The interval can be overridden
for tests. The capture lifecycle still needs to provide the reader and call
`finish` when its capture terminates; reconnect is supported at the stream
layer, while reconnecting browser clients should open a new WebSocket.
