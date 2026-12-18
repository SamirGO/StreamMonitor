"""Trusted-operator stream probes. URLs and raw upstream errors are never reported."""
from __future__ import annotations

import concurrent.futures
import json
import math
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

MAX_PLAYLIST = 1024 * 1024


class ProbeError(Exception):
    """A sanitized, user-facing probe failure."""


@dataclass(frozen=True)
class Stream:
    name: str
    url: str
    kind: str


@dataclass
class Result:
    name: str
    kind: str
    status: str
    detail: str
    latency_ms: int
    checked_at: str
    video: str | None = None
    audio: str | None = None
    live: bool | None = None
    sequence: int | None = None
    target_duration: float | None = None
    segments: int | None = None


@dataclass(frozen=True)
class Config:
    streams: tuple[Stream, ...]
    interval: float = 10
    timeout: float = 5
    stall_after: float = 30
    workers: int = 4


def load_config(path: str | Path) -> Config:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Configuration must be an object.")
    def number(key, default, low, high):
        val = data.get(key, default)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or not low <= val <= high:
            raise ValueError(f"{key} must be between {low} and {high}.")
        return val
    raw = data.get("streams")
    if not isinstance(raw, list) or not raw or len(raw) > 200:
        raise ValueError("Provide 1–200 streams.")
    streams, names = [], set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Every stream must be an object.")
        name, url, kind = (item.get(k) for k in ("name", "url", "kind"))
        if not isinstance(name, str) or not name.strip() or len(name) > 100 or name in names or not name.isprintable():
            raise ValueError("Stream names must be unique, printable and 1–100 characters.")
        if kind not in ("hls", "rtmp") or not isinstance(url, str):
            raise ValueError("Each stream needs a URL and kind (hls or rtmp).")
        try:
            u = urllib.parse.urlsplit(url)
            allowed = ("http", "https") if kind == "hls" else ("rtmp", "rtmps")
            if u.scheme not in allowed or not u.hostname or any(x.isspace() for x in url):
                raise ValueError()
        except ValueError:
            raise ValueError(f"Invalid {kind} URL for stream {name}.") from None
        names.add(name)
        streams.append(Stream(name, url, kind))
    workers = number("workers", 4, 1, 16)
    if not isinstance(workers, int):
        raise ValueError("workers must be an integer.")
    return Config(tuple(streams), number("interval", 10, 1, 3600), number("timeout", 5, 1, 120),
                  number("stall_after", 30, 5, 3600), workers)


@dataclass(frozen=True)
class Playlist:
    variants: tuple[str, ...]
    segments: tuple[str, ...]
    sequence: int
    target_duration: float | None
    live: bool


def parse_playlist(text: str) -> Playlist:
    lines = [line.strip() for line in text.lstrip("\ufeff").splitlines() if line.strip()]
    if not lines or lines[0] != "#EXTM3U":
        raise ProbeError("Response is not an HLS playlist")
    variants, segments = [], []
    is_variant = False
    is_segment = False
    sequence, target, live = 0, None, True
    for line in lines[1:]:
        if line.startswith("#EXT-X-STREAM-INF:"):
            is_variant = True
        elif line.startswith("#EXTINF:"):
            is_segment = True
        elif line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                sequence = int(line.split(":", 1)[1])
                if sequence < 0:
                    raise ValueError()
            except ValueError:
                raise ProbeError("Invalid media sequence") from None
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            try:
                target = float(line.split(":", 1)[1])
                if not math.isfinite(target) or target <= 0:
                    raise ValueError()
            except ValueError:
                raise ProbeError("Invalid target duration") from None
        elif line == "#EXT-X-ENDLIST":
            live = False
        elif not line.startswith("#"):
            if is_variant:
                variants.append(line)
                is_variant = False
            elif is_segment:
                segments.append(line)
                is_segment = False
    if not variants and not segments:
        raise ProbeError("Playlist contains no complete media segments")
    if variants and segments:
        raise ProbeError("Invalid mixed master and media playlist")
    return Playlist(tuple(variants), tuple(segments), sequence, target, live)


class HTTPOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme not in ("http", "https"):
            raise ProbeError("Non-HTTP redirect rejected")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def http_get(url: str, timeout: float, *, segment: bool = False) -> tuple[bytes, str]:
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ProbeError("Non-HTTP playlist reference rejected")
    headers = {"User-Agent": "StreamMonitor/0.1", "Accept-Encoding": "identity"}
    if segment:
        headers["Range"] = "bytes=0-1023"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.build_opener(HTTPOnlyRedirect()).open(req, timeout=timeout) as response:
            content = response.read(1024 if segment else MAX_PLAYLIST + 1)
            if not content:
                raise ProbeError("Empty segment response" if segment else "Empty playlist response")
            if not segment and len(content) > MAX_PLAYLIST:
                raise ProbeError("Playlist exceeds size limit")
            return content, response.geturl()
    except urllib.error.HTTPError as error:
        raise ProbeError(f"HTTP {error.code}") from None
    except (OSError, urllib.error.URLError, ValueError):
        raise ProbeError("HTTP connection failed or timed out") from None


def probe_hls(url: str, timeout: float) -> tuple[Playlist, str]:
    deadline = time.monotonic() + timeout
    def remaining():
        left = deadline - time.monotonic()
        if left <= 0:
            raise ProbeError("HLS probe deadline exceeded")
        return left
    visited = set()
    for _ in range(4):
        if url in visited:
            raise ProbeError("Playlist reference cycle")
        visited.add(url)
        body, final = http_get(url, remaining())
        try:
            playlist = parse_playlist(body.decode("utf-8-sig"))
        except UnicodeDecodeError:
            raise ProbeError("Invalid UTF-8 playlist") from None
        if playlist.variants:
            url = urllib.parse.urljoin(final, playlist.variants[0])
            continue
        last = urllib.parse.urljoin(final, playlist.segments[-1])
        http_get(last, remaining(), segment=True)
        # Strip rotating signatures/fragments from the progress identifier.
        parsed = urllib.parse.urlsplit(last)
        fingerprint = f"{playlist.sequence + len(playlist.segments)-1}:{parsed.path}"
        return playlist, fingerprint
    raise ProbeError("Playlist nesting limit exceeded")


def probe_rtmp(url: str, timeout: float) -> tuple[str | None, str | None]:
    exe = shutil.which("ffprobe")
    if not exe:
        raise ProbeError("Install FFmpeg/ffprobe to monitor RTMP")
    args = [exe, "-v", "error", "-protocol_whitelist", "rtmp,rtmps,tcp,tls",
            "-analyzeduration", "3000000", "-probesize", "2000000",
            "-show_entries", "stream=codec_type,codec_name,width,height,sample_rate",
            "-of", "json", url]
    try:
        completed = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise ProbeError("RTMP probe timed out") from None
    except OSError:
        raise ProbeError("Unable to run ffprobe") from None
    if completed.returncode:
        raise ProbeError("RTMP probe failed")
    try:
        streams = json.loads(completed.stdout).get("streams", [])
        video = next((f'{s.get("codec_name", "?")} {s.get("width", "?")}×{s.get("height", "?")}'
                      for s in streams if s.get("codec_type") == "video"), None)
        audio = next((f'{s.get("codec_name", "?")} {s.get("sample_rate", "?")} Hz'
                      for s in streams if s.get("codec_type") == "audio"), None)
    except (AttributeError, TypeError, ValueError):
        raise ProbeError("Invalid ffprobe response") from None
    if not video and not audio:
        raise ProbeError("No audio or video tracks found")
    return video, audio


class Monitor:
    def __init__(self, config: Config):
        self.config = config
        self.progress: dict[str, tuple[str, float]] = {}
        self.previous: dict[str, str] = {}

    def check(self, stream: Stream) -> Result:
        start = time.monotonic()
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        result = Result(stream.name, stream.kind, "up", "", 0, stamp)
        try:
            if stream.kind == "hls":
                playlist, fingerprint = probe_hls(stream.url, self.config.timeout)
                result.live = playlist.live
                result.sequence = playlist.sequence
                result.target_duration = playlist.target_duration
                result.segments = len(playlist.segments)
                result.detail = "Media playlist and latest segment reachable"
                if playlist.live:
                    now = time.monotonic()
                    old = self.progress.get(stream.name)
                    if old is None or old[0] != fingerprint:
                        self.progress[stream.name] = (fingerprint, now)
                    elif now - old[1] >= max(self.config.stall_after, 3 * (playlist.target_duration or 0)):
                        result.status = "stalled"
                        result.detail = "Live media sequence has stopped advancing"
                else:
                    self.progress.pop(stream.name, None)
                    result.detail = "Completed playlist and latest segment reachable"
            else:
                result.video, result.audio = probe_rtmp(stream.url, self.config.timeout)
                result.detail = "Media track metadata received"
        except ProbeError as error:
            result.status, result.detail = "down", str(error)
        except Exception:
            result.status, result.detail = "down", "Unexpected probe failure"
        result.latency_ms = round((time.monotonic() - start) * 1000)
        return result

    def poll(self) -> tuple[list[Result], list[dict]]:
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.config.workers) as pool:
            results = list(pool.map(self.check, self.config.streams))
        events = []
        for r in results:
            old = self.previous.get(r.name)
            if old != r.status:
                events.append({"name": r.name, "from": old, "to": r.status, "at": r.checked_at,
                               "detail": r.detail})
            self.previous[r.name] = r.status
        return results, events


def serialize(results: list[Result], events: list[dict]) -> dict:
    return {"streams": [asdict(r) for r in results], "events": events}
