# StreamMonitor

A lightweight, local-first health monitor for live and on-demand video streams. It is designed for independent broadcasters, developers, streaming operators and homelabs that want actionable availability checks without a hosted service.

## Features

- **HLS:** master and media playlist parsing, latest segment reachability, live progress and stalled-playlist detection.
- **RTMP/RTMPS:** timed `ffprobe` metadata checks, video codec/resolution and audio codec/sample rate (FFmpeg required).
- **Monitoring:** bounded worker pool, configurable poll interval/timeouts, console alerts on status changes, JSON-lines output and process exit code for automation.
- **Dashboard:** responsive local browser view of stream status, timing and the latest 100 status changes; no cloud services or analytics.
- **Dependencies:** Python 3.10+ standard library. FFmpeg is optional for HLS, required for RTMP and the synthetic media demo.

## Quick start

Clone or unpack this repository, then open a terminal in its root. On Windows use `py -3` in place of `python` if necessary.

```sh
# Linux/macOS
cp config.example.json config.json
# Windows PowerShell: Copy-Item config.example.json config.json

# Check once (JSON output; exit 1 if any stream is down)
python -m streammonitor --config config.json --once --json

# Continuous checks and local dashboard
python -m streammonitor --config config.json --dashboard
```

Open http://127.0.0.1:8765 in your browser. Stop the monitor with Ctrl+C.

### Try the synthetic demo

Install FFmpeg with libx264 and run the following in one terminal:

```sh
python tools/demo.py
```

The script generates test bars and a sine tone as an eight-second HLS VOD clip and serves them locally. In a second terminal run:

```sh
python -m streammonitor --config config.example.json --dashboard
```

### Configure your streams

Create a private `config.json` from the example and replace the URLs with endpoints you own or are authorized to monitor.

```json
{
  "interval": 10,
  "timeout": 5,
  "stall_after": 30,
  "workers": 4,
  "streams": [
    {"name": "Demo HLS", "kind": "hls", "url": "http://127.0.0.1:9000/stream.m3u8"},
    {"name": "Demo RTMP", "kind": "rtmp", "url": "rtmp://127.0.0.1/live/demo"}
  ]
}
```

| Setting | Meaning |
|---|---|
| interval | Seconds to wait between completed check cycles (1–3600) |
| timeout | Target per-probe time budget, and ffprobe process timeout (1–120 seconds) |
| stall_after | Seconds of unchanged HLS progress before reporting a stall, with a minimum of 3 target durations |
| workers | Maximum concurrent checks (1–16) |
| streams | 1–200 distinct named endpoints |

Status values: `up`, `down`, and `stalled`. A stalled HLS playlist is detected after more than one check; a single `--once` run cannot determine progression. VOD playlists marked ENDLIST are not considered stalled.

Optional installation with local packaging tools: `python -m pip install .`. After installation use `streammonitor --config config.json --dashboard`.

## Design and limitations

- HLS selects the first listed variant and follows at most four playlist levels. It requests the first kilobyte of the newest complete segment, not a full decode. A reachable response alone cannot confirm playable frames, synchronization, audio quality, all variants or encrypted content.
- Low-latency partial segments, byte range validation, DRM and authenticated request headers are not comprehensively supported. HLS HTTP timeouts are socket-operation timeouts; the target per-probe budget is enforced between requests, not a guaranteed hard wall-clock limit for slow trickle responses.
- RTMP uses metadata returned by ffprobe; it does not continuously decode media or measure end-to-end latency. Live RTMP behavior varies by server. Probe duration is elapsed check time, not broadcast delivery latency.
- Events are in memory, not persisted after restart. Console status changes are the included notification mechanism. No email, SMS or webhooks are sent.
- The dashboard is bound to loopback, read-only and intended for one trusted local operator. It has no authentication and must not be exposed to the internet. Cross-host requests are rejected by Host validation.
- The configuration is trusted input. Only probe endpoints you are authorized to use; HLS playlists may refer to other HTTP(S) endpoints. URLs and raw upstream exceptions are excluded from status output, but credentials in RTMP URLs can still be visible to local process inspection. Never commit real stream keys, credentials or private URLs.
- This is an early release, not a replacement for a fully redundant broadcast monitoring platform.

## Development

```sh
python -m unittest discover -s tests -v
```

Tests include an isolated local HTTP fixture, master and media parsing, missing segment detection, progress stalls and recovery, configuration validation, and mocked RTMP metadata/error handling. A GitHub Actions workflow is provided for Windows, macOS and Linux with Python 3.10/3.12; hosted runs will start after the repository is published.

Contributions are welcome: please see [CONTRIBUTING.md](CONTRIBUTING.md) for the development workflow and suggested areas of improvement.

## License

MIT. See [LICENSE](LICENSE).
