# Flamegraph Study - Day 1

## Flamegraph kya hai?
- X-axis = Time, jitni chaudi patti utna zyada time
- Y-axis = Call Stack, upar wala function neeche wale ko call karta hai

## TachyonPulse me kaise use hoga?
- Sampler har 2 sec me samples bhejega
- Frontend ko D3.js se live flamegraph banana hai
- Blocker function ko Red colour se highlight karna hai

## Tools
- React + Vite for UI
- D3.js for Flamegraph rendering
- WebSocket / Polling for live updates