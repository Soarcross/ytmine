"""download.fetch_file against a throwaway http server on 127.0.0.1."""

import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

# Imported here, at collection time: the autouse fixture replaces `download.fetch_file`.
from ytmine import download
from ytmine.download import DownloadError
from ytmine.download import fetch_file as real_fetch_file

BODY = bytes(range(256)) * 2048  # 512 KiB, a few chunks


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/ok":
            self.send_response(200)
            self.send_header("Content-Length", str(len(BODY)))
            self.end_headers()
            self.wfile.write(BODY)
        elif self.path == "/nolength":
            self.send_response(200)
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(BODY)
        elif self.path == "/truncated":
            self.send_response(200)
            self.send_header("Content-Length", str(len(BODY)))
            self.end_headers()
            self.wfile.write(BODY[: len(BODY) // 2])
            self.wfile.flush()
            self.close_connection = True
        else:
            self.send_error(404)


@pytest.fixture(scope="module")
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def leftovers(folder):
    return sorted(p.name for p in folder.iterdir())


def test_downloads_a_file_with_progress(server, tmp_path):
    calls = []
    dest = tmp_path / "sub" / "file.bin"
    got = real_fetch_file(f"{server}/ok", dest, lambda r, t: calls.append((r, t)))
    assert got == dest and dest.read_bytes() == BODY
    assert calls and calls[-1] == (len(BODY), len(BODY))
    assert [r for r, _ in calls] == sorted(r for r, _ in calls)
    assert {t for _, t in calls} == {len(BODY)}
    assert leftovers(dest.parent) == ["file.bin"]


def test_total_is_zero_when_the_server_does_not_say(server, tmp_path):
    calls = []
    dest = tmp_path / "f.bin"
    real_fetch_file(f"{server}/nolength", dest, lambda r, t: calls.append((r, t)))
    assert dest.read_bytes() == BODY
    assert {t for _, t in calls} == {0}


def test_matching_sha256_is_accepted(server, tmp_path):
    digest = hashlib.sha256(BODY).hexdigest()
    assert real_fetch_file(f"{server}/ok", tmp_path / "f", sha256=digest).read_bytes() == BODY


def test_sha_mismatch_fails_and_leaves_nothing(server, tmp_path):
    dest = tmp_path / "f"
    with pytest.raises(DownloadError, match="not the expected"):
        real_fetch_file(f"{server}/ok", dest, sha256="0" * 64)
    assert leftovers(tmp_path) == []


def test_a_failed_download_keeps_the_file_that_was_there(server, tmp_path):
    dest = tmp_path / "f"
    dest.write_bytes(b"old")
    with pytest.raises(DownloadError):
        real_fetch_file(f"{server}/ok", dest, sha256="0" * 64)
    assert dest.read_bytes() == b"old" and leftovers(tmp_path) == ["f"]


def test_truncated_download_is_reported(server, tmp_path):
    dest = tmp_path / "f"
    with pytest.raises(DownloadError):
        real_fetch_file(f"{server}/truncated", dest)
    assert leftovers(tmp_path) == []


def test_not_found_is_a_download_error(server, tmp_path):
    with pytest.raises(DownloadError, match="404"):
        real_fetch_file(f"{server}/missing", tmp_path / "f")
    assert leftovers(tmp_path) == []


def test_unreachable_server_is_a_download_error(tmp_path):
    with pytest.raises(DownloadError, match="Download failed"):
        real_fetch_file("http://127.0.0.1:1/x", tmp_path / "f")
    assert leftovers(tmp_path) == []


def test_a_file_over_the_limit_is_refused(server, tmp_path, monkeypatch):
    monkeypatch.setattr(download, "MAX_BYTES", 1000)
    with pytest.raises(DownloadError, match="larger than expected"):
        real_fetch_file(f"{server}/ok", tmp_path / "f")
    assert leftovers(tmp_path) == []


def test_tests_cannot_reach_the_network_by_accident():
    # the autouse fixture in conftest.py
    with pytest.raises(DownloadError, match="network disabled"):
        download.fetch_file("https://example.invalid/x", None)
