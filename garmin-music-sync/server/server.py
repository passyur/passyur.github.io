#!/usr/bin/env python3
"""Minimal media server for the Connect IQ personal-music applet.

Serves two things:
    GET /catalog     -> JSON listing of available tracks
    GET /track/<id>  -> the audio bytes

Run it wherever your music lives - a phone (Termux), a NAS, a VPS:

    python3 server.py --dir ~/Music --port 8443

IMPORTANT: this serves plain HTTP. Real watch hardware requires HTTPS with a
certificate the device trusts, and will refuse a self-signed one. Put this
behind a reverse proxy holding a real certificate before pointing a watch at
it. Plain HTTP works only against the Connect IQ simulator with the device
HTTPS requirement disabled. See ../README.md.
"""

import argparse
import json
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlparse

AUDIO_TYPES = {".mp3": "mp3", ".m4a": "m4a", ".wav": "wav", ".aac": "adts"}

MIME_TYPES = {
    "mp3": "audio/mpeg",
    "m4a": "audio/mp4",
    "wav": "audio/wav",
    "adts": "audio/aac",
}


def scan(root):
    """Map a stable id -> track metadata for every audio file under root."""
    tracks = {}
    for dirpath, _, filenames in os.walk(root):
        for name in sorted(filenames):
            ext = os.path.splitext(name)[1].lower()
            if ext not in AUDIO_TYPES:
                continue

            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root)
            # Path-derived id, so ids stay stable across restarts.
            track_id = rel.replace(os.sep, "|")

            tracks[track_id] = {
                "id": track_id,
                "title": os.path.splitext(name)[0],
                "artist": os.path.basename(dirpath) or "Unknown",
                "type": AUDIO_TYPES[ext],
                "path": path,
                "size": os.path.getsize(path),
            }
    return tracks


class Handler(BaseHTTPRequestHandler):
    root = None
    base_url = None

    def do_GET(self):
        path = urlparse(self.path).path

        if path == "/catalog":
            self.send_catalog()
        elif path.startswith("/track/"):
            self.send_track(unquote(path[len("/track/"):]))
        else:
            self.send_error(404, "Not found")

    def send_catalog(self):
        tracks = scan(self.root)
        payload = {
            "tracks": [
                {
                    "id": t["id"],
                    "title": t["title"],
                    "artist": t["artist"],
                    "type": t["type"],
                    "size": t["size"],
                    # Ids contain spaces and separators, so they must be
                    # percent-encoded here - the watch will not fix this up.
                    "url": "{}/track/{}".format(
                        self.base_url, quote(t["id"], safe="")
                    ),
                }
                for t in tracks.values()
            ]
        }

        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_track(self, track_id):
        tracks = scan(self.root)
        track = tracks.get(track_id)

        if track is None:
            self.send_error(404, "Unknown track")
            return

        # Re-check containment: ids come off the wire and must not escape root.
        real = os.path.realpath(track["path"])
        if not real.startswith(os.path.realpath(self.root) + os.sep):
            self.send_error(403, "Forbidden")
            return

        ctype = MIME_TYPES.get(track["type"]) or (
            mimetypes.guess_type(real)[0] or "application/octet-stream"
        )

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(track["size"]))
        self.end_headers()

        with open(real, "rb") as handle:
            while True:
                chunk = handle.read(64 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", required=True, help="directory of audio files")
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument(
        "--base-url",
        help="public base URL the watch will use, e.g. https://music.example.com",
    )
    args = parser.parse_args()

    root = os.path.realpath(os.path.expanduser(args.dir))
    if not os.path.isdir(root):
        raise SystemExit("not a directory: {}".format(root))

    Handler.root = root
    Handler.base_url = (args.base_url or "http://localhost:{}".format(args.port)).rstrip("/")

    found = len(scan(root))
    print("Serving {} track(s) from {}".format(found, root))
    print("Catalog: {}/catalog".format(Handler.base_url))
    if Handler.base_url.startswith("http://"):
        print("WARNING: plain HTTP - simulator only, real watches will refuse this.")

    ThreadingHTTPServer(("0.0.0.0", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
