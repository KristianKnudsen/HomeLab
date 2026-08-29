"""/storage/download forwards an incoming Range header to filebrowser and
mirrors back whatever it answers with — this is what makes <video>/<audio>
seeking work client-side (see frontend/lib/mediaPlayer.js). A fake
filebrowser backend here actually honors ranges (unlike the FAKE_FS one in
conftest.py, which only covers directory listings).
"""
from api import storage

FULL_CONTENT = b"0123456789" * 10  # 100 bytes


class _FakeStreamContent:
    def __init__(self, data):
        self._data = data

    async def iter_chunked(self, n):
        yield self._data


class _FakeDownloadResponse:
    def __init__(self, status, data, headers):
        self.status = status
        self.content = _FakeStreamContent(data)
        self.headers = headers

    def close(self):
        pass


async def _fake_fb_call_download(method, path, params=None, headers=None, **kwargs):
    range_header = (headers or {}).get("Range")
    if range_header:
        start, end = range_header.removeprefix("bytes=").split("-")
        start, end = int(start), int(end)
        chunk = FULL_CONTENT[start:end + 1]
        return _FakeDownloadResponse(206, chunk, {
            "Content-Length": str(len(chunk)),
            "Content-Range": f"bytes {start}-{end}/{len(FULL_CONTENT)}",
            "Content-Type": "audio/mpeg",
        })
    return _FakeDownloadResponse(200, FULL_CONTENT, {
        "Content-Length": str(len(FULL_CONTENT)),
        "Content-Type": "audio/mpeg",
    })


def test_download_forwards_range_and_returns_partial_content(client, alice_cookies, monkeypatch):
    monkeypatch.setattr(storage, "fb_call", _fake_fb_call_download)
    r = client.get(
        "/storage/download", params={"path": "/song.mp3"},
        headers={**alice_cookies, "Range": "bytes=10-19"},
    )
    assert r.status_code == 206
    assert r.headers["content-range"] == "bytes 10-19/100"
    assert r.content == FULL_CONTENT[10:20]


def test_download_without_range_returns_full_content(client, alice_cookies, monkeypatch):
    monkeypatch.setattr(storage, "fb_call", _fake_fb_call_download)
    r = client.get("/storage/download", params={"path": "/song.mp3"}, headers=alice_cookies)
    assert r.status_code == 200
    assert r.content == FULL_CONTENT


def test_download_sets_inline_disposition_not_attachment(client, alice_cookies, monkeypatch):
    # inline (not attachment) is what lets a <video>/<audio> element play
    # this directly — the UI's Download button forces a save on its own
    # via <a download>, independent of this header.
    monkeypatch.setattr(storage, "fb_call", _fake_fb_call_download)
    r = client.get("/storage/download", params={"path": "/song.mp3"}, headers=alice_cookies)
    assert r.headers["content-disposition"].startswith("inline")
