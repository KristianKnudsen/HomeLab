# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A personal home-lab dashboard for a Raspberry Pi: FastAPI backend (`api/`), vanilla-JS frontend with no build step (`frontend/`). Three features: router client list (via the `asusrouter` package), an RTSP camera feed (go2rtc + WebRTC), and a file storage browser that proxies FileBrowser Quantum rather than touching disk itself.

## Commands

- Run locally (Windows): `run.bat` — launches go2rtc, filebrowser, and `uvicorn api.main:app --reload` inside one Windows Job Object, so closing the window kills all three. This exists because `uvicorn --reload`'s worker subprocess doesn't reliably die with its parent on Windows otherwise — see the comments in `run.ps1` before changing the launch sequence.
- Kill anything left running by port (doesn't rely on the Job Object): `stop.bat`.
- Run the whole test suite: `pytest` (rootdir config in `pytest.ini`; test-only deps — `pytest`, `httpx` — in `requirements-dev.txt`).
- Run one test file: `pytest tests/test_encryption.py`.
- Run one test: `pytest tests/test_storage_scoping.py::test_member_cannot_traverse_out_of_their_folder`.
- Docker: `docker-compose -f deploy/docker-compose.yml up` (services: `api`, `filebrowser`, `go2rtc`).

## Architecture

### Auth
Cookie sessions (`api/security.py`): login issues a random token; only its SHA-256 hash is ever stored (`sessions` table) or looked up. Passwords are bcrypt. Login attempts and encrypted-folder unlock attempts share the same throttling helpers (`check_login_lockout`/`record_failed_login`/`clear_login_failures`) and the same `login_failures` table, just keyed differently — `username` for login, `"{user_id}:{folder_real_path}"` for unlock — so a folder passphrase can't be brute-forced any more freely than a login can.

### Per-user storage isolation
FileBrowser Quantum has no concept of multiple users — one shared service account (`api/filebrowser_client.py`) does all the real I/O against it. **`resolve_scope()` / `to_virtual()` in `api/security.py` are the entire isolation boundary**, not anything in the route handlers: every `api/storage.py` route resolves the caller's virtual path to a real path via `resolve_scope` before calling FileBrowser, and translates back via `to_virtual` before responding. Admin's virtual path is the real path unchanged; a member's virtual root (`"/"`) transparently maps to `/users/<username>`, and `resolve_scope` alone is what makes it impossible for them to address anything outside that.

### Encrypted folders
Server-side envelope encryption (`api/encryption.py`, `api/db.py`), layered on top of the plain storage system. Threat model is explicitly "someone pulls the disk," not a compromised server process. Things that aren't obvious from any single file:
- A folder's File Encryption Key (FEK) is generated once and stored **wrapped** (under a Scrypt-derived key) in `encrypted_folders`. The raw FEK only ever exists unwrapped in memory, in `security.py`'s per-session `_unlock_cache` (keyed by session `token_hash`) — never on disk. No recovery path by design: lose the passphrase, lose the data.
- Files are AES-256-GCM encrypted in fixed-size chunks with **no on-disk header**. An earlier version stored plaintext size in a file header and derived it arithmetically from FileBrowser's reported size — that broke against a real instance, which rounds reported size up to the filesystem block size rather than reporting the exact byte count. Plaintext size and each file's nonce prefix now live in the `encrypted_files` table instead; never re-derive them from FileBrowser's stat.
- Names are opaque on disk too (`encryption.generate_opaque_name()`); the real name is encrypted and looked up via `encrypted_names`. Since names no longer collide "for free" the way a real filesystem provides, `api/storage.py`'s upload/mkdir routes replicate that manually (`_find_encrypted_child_by_name`): re-uploading a same-named file overwrites in place, a same-named folder/file 409s.
- Every `api/storage.py` route gates on lock state through the same `_require_unlocked()` helper, which calls `security.find_enclosing_encrypted_folder()` — a prefix match, so anything nested under an encrypted root inherits its FEK automatically. Creating an independently-encrypted folder nested inside another is rejected (400): one FEK per zone.

### Client-side routing
`frontend/index.html`'s router keeps the URL in sync with the visible page via `pushState`/`popstate`, no framework. Inside `frontend/pages/storage/`, the URL normally mirrors the real storage path — **except inside an unlocked encrypted folder**, where real paths are opaque, so navigation deeper is client-side only (`inEncryptedZone` in `storage/script.js`): the URL stays pinned at wherever the zone was entered, and a refresh always drops back to that root. The breadcrumb is an explicit `{name, path}` stack pushed at click time (`enterFolder`), not derived from splitting the current path, for the same reason.

### Media playback and Range requests
`api/storage.py`'s download route forwards/emulates HTTP Range requests so `frontend/lib/mediaPlayer.js`'s `<video>`/`<audio>` elements can seek. For encrypted files this means mapping a plaintext byte range onto the ciphertext chunk(s) that contain it (`_parse_range_header` + the chunk-index arithmetic) rather than forwarding the Range header verbatim to FileBrowser. `tests/test_encryption.py`'s chunk-boundary-straddling test exists because that mapping is the easiest place to introduce an off-by-one — extend it rather than trusting a quick manual check if you touch that code.
