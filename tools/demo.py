"""Generate a synthetic 8-second HLS clip, then serve it on loopback."""
import shutil
import subprocess
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

def main():
    exe = shutil.which("ffmpeg")
    if not exe:
        print("FFmpeg is required for the demo.", file=sys.stderr)
        return 1
    folder = Path("demo-media").resolve()
    folder.mkdir(exist_ok=True)
    subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                    "-t", "8", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-g", "50", "-sc_threshold", "0", "-c:a", "aac",
                    "-f", "hls", "-hls_time", "2", "-hls_playlist_type", "vod",
                    str(folder/"stream.m3u8")], check=True)
    print("Demo HLS: http://127.0.0.1:9000/stream.m3u8", flush=True)
    with ThreadingHTTPServer(("127.0.0.1", 9000), partial(SimpleHTTPRequestHandler, directory=str(folder))) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
