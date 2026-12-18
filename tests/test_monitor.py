import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from streammonitor.core import (Config, Monitor, ProbeError, Stream,
    load_config, parse_playlist, probe_hls, probe_rtmp)

MEDIA = """#EXTM3U
#EXT-X-TARGETDURATION:2
#EXT-X-MEDIA-SEQUENCE:4
#EXTINF:2,
part4.ts
#EXTINF:2,
part5.ts
"""
MASTER = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=1000000
media/index.m3u8
"""


class ParserTests(unittest.TestCase):
    def test_master(self):
        self.assertEqual(parse_playlist(MASTER).variants, ("media/index.m3u8",))

    def test_media(self):
        p = parse_playlist(MEDIA)
        self.assertEqual(p.sequence, 4)
        self.assertEqual(p.target_duration, 2)
        self.assertTrue(p.live)
        self.assertEqual(p.segments[-1], "part5.ts")

    def test_vod(self):
        self.assertFalse(parse_playlist(MEDIA + "#EXT-X-ENDLIST\n").live)

    def test_invalid(self):
        for sample in ("not a playlist", "#EXTM3U\n", MEDIA.replace("SEQUENCE:4", "SEQUENCE:-1"),
                       MEDIA.replace("DURATION:2", "DURATION:nan")):
            with self.subTest(sample=sample):
                with self.assertRaises(ProbeError):
                    parse_playlist(sample)


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path == "/master.m3u8":
                    body = MASTER.encode()
                elif self.path == "/media/index.m3u8":
                    body = MEDIA.encode()
                elif self.path == "/media/part5.ts":
                    body = b"synthetic segment"
                elif self.path == "/broken.m3u8":
                    body = MEDIA.replace("part5.ts", "absent.ts").encode()
                elif self.path == "/cycle.m3u8":
                    body = MASTER.replace("media/index.m3u8", "cycle.m3u8").encode()
                elif self.path == "/file-scheme.m3u8":
                    body = MASTER.replace("media/index.m3u8", "file:///etc/passwd").encode()
                elif self.path == "/vod.m3u8":
                    body = (MEDIA.replace("part5.ts", "/media/part5.ts") + "#EXT-X-ENDLIST\n").encode()
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def test_relative_variant_and_segment(self):
        p, fingerprint = probe_hls(self.base + "/master.m3u8", 3)
        self.assertEqual(fingerprint, "5:/media/part5.ts")
        self.assertTrue(p.live)

    def test_broken_segment(self):
        with self.assertRaisesRegex(ProbeError, "HTTP 404"):
            probe_hls(self.base + "/broken.m3u8", 3)

    def test_cycle_and_protocol(self):
        for path in ("/cycle.m3u8", "/file-scheme.m3u8"):
            with self.assertRaises(ProbeError):
                probe_hls(self.base + path, 3)

    def test_stall_and_transition(self):
        stream = Stream("Demo", self.base + "/master.m3u8", "hls")
        monitor = Monitor(Config((stream,), stall_after=5))
        results, events = monitor.poll()
        self.assertEqual(results[0].status, "up")
        self.assertEqual(events[0]["to"], "up")
        self.assertEqual(monitor.poll()[1], [])
        tag, at = monitor.progress["Demo"]
        monitor.progress["Demo"] = (tag, at - 20)
        results, events = monitor.poll()
        self.assertEqual(results[0].status, "stalled")
        self.assertEqual(events[0]["from"], "up")
        monitor.progress["Demo"] = ("old-segment", at - 20)
        self.assertEqual(monitor.poll()[0][0].status, "up")

    def test_vod_does_not_stall(self):
        stream = Stream("VOD", self.base + "/vod.m3u8", "hls")
        monitor = Monitor(Config((stream,), stall_after=5))
        monitor.progress["VOD"] = ("5:/media/part5.ts", 0)
        self.assertEqual(monitor.poll()[0][0].status, "up")
        self.assertNotIn("VOD", monitor.progress)


class ConfigTests(unittest.TestCase):
    def test_config_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            good = {"streams": [{"name": "Demo", "kind": "hls", "url": "http://127.0.0.1:9000/live.m3u8"}]}
            path.write_text(json.dumps(good))
            self.assertEqual(load_config(path).streams[0].name, "Demo")
            good["streams"][0]["url"] = "file:///tmp/demo"
            path.write_text(json.dumps(good))
            with self.assertRaises(ValueError):
                load_config(path)

    def test_duplicate_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            s = {"name": "same", "kind": "hls", "url": "https://example.org/index.m3u8"}
            path.write_text(json.dumps({"streams": [s, s]}))
            with self.assertRaises(ValueError):
                load_config(path)


class RTMPTests(unittest.TestCase):
    @patch("streammonitor.core.shutil.which", return_value="/example/ffprobe")
    @patch("streammonitor.core.subprocess.run")
    def test_metadata(self, run, _):
        data = {"streams": [{"codec_type": "video", "codec_name": "h264", "width": 1280, "height": 720},
                            {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000"}]}
        run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(data))
        self.assertEqual(probe_rtmp("rtmp://example.org/live/demo", 5), ("h264 1280×720", "aac 48000 Hz"))
        self.assertEqual(run.call_args.kwargs["timeout"], 5)

    @patch("streammonitor.core.shutil.which", return_value=None)
    def test_missing_ffprobe(self, _):
        with self.assertRaisesRegex(ProbeError, "Install FFmpeg"):
            probe_rtmp("rtmp://example.org/live/demo", 5)

    @patch("streammonitor.core.shutil.which", return_value="/example/ffprobe")
    @patch("streammonitor.core.subprocess.run")
    def test_errors_are_sanitized(self, run, _):
        run.return_value = SimpleNamespace(returncode=1, stdout="", stderr="rtmp://example.org/private-token")
        with self.assertRaisesRegex(ProbeError, "^RTMP probe failed$"):
            probe_rtmp("rtmp://example.org/private-token", 5)

if __name__ == "__main__":
    unittest.main()
