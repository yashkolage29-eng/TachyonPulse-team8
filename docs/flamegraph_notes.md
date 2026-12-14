# Flamegraph Study - Day 1

## What is a Flamegraph?
- X-axis = Time, wider bar means more time spent
- Y-axis = Call Stack, the function on top calls the function below it
- Colour does not mean time, it is only used to differentiate functions

## How will it be used in TachyonPulse?
- Sampler will send samples every 2 seconds
- Frontend will build a live flamegraph using D3.js
- Blocker function will be highlighted in Red colour
- In Differential view, 2 flamegraphs will be compared

## Tools
- React + Vite for UI
- D3.js for Flamegraph rendering
- WebSocket / Polling for live updates (every 2 sec)