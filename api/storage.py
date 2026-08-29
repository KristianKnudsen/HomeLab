import asyncio
import mimetypes
import secrets
from pathlib import Path
from urllib.parse import quote

from cryptography.exceptions import InvalidTag
from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from . import db
from . import encryption
from . import security
from .filebrowser_client import FB_SOURCE, fb_call, fb_child_path, fb_mkdir
from .security import User, resolve_scope, safe_filename, to_virtual

FRONTEND = Path(__file__).parent.parent / "frontend"

# ── Storage (proxies FileBrowser Quantum via filebrowser_client.py) ──
#
# Every route below is confined to the caller's own /<username> folder by
# resolve_scope()/to_virtual() (api/security.py) — admin is unrestricted,
# everyone else can't see or touch anything outside their own folder no
# matter what path they send. See security.py for the full explanation.
#
# Encrypted folders (api/encryption.py + the "Encrypted folders" section
# of api/security.py) layer on top of that: every route below also checks
# whether the resolved real path falls inside an encrypted folder and, if
# so, whether the caller's session has it unlocked — same enforcement
# point for every operation, via _require_unlocked() below.

router = APIRouter(prefix="/storage", tags=["storage"])

ENCRYPT_KDF_N, ENCRYPT_KDF_R, ENCRYPT_KDF_P = 2 ** 15, 8, 1

def _require_unlocked(real: str, token_hash: str) -> bytes | None:
    """None if `real` isn't inside any encrypted folder — proceed as a
    normal plain file/folder. Otherwise the raw FEK if the caller's
    session has that folder unlocked, or a 403 if it doesn't."""
    root = security.find_enclosing_encrypted_folder(real)
    if root is None:
        return None
    fek = security.get_unlocked_fek(token_hash, root["real_path"])
    if fek is None:
        raise HTTPException(403, "folder is locked")
    return fek

def _parse_range_header(range_header: str | None, total_size: int) -> tuple[int, int, bool]:
    """Returns (start, end, is_partial) as an inclusive plaintext byte
    range. Raises a 400 on a malformed header, a 416 on an unsatisfiable
    one. A comma-separated multi-range request just uses its first range
    (the plain-file path doesn't support multi-range either — no
    regression). No Range header at all -> the full body, not partial."""
    if not range_header:
        return 0, total_size - 1, False
    if total_size == 0:
        raise HTTPException(416, "range not satisfiable", headers={"Content-Range": "bytes */0"})

    try:
        spec = range_header.removeprefix("bytes=").split(",", 1)[0]
        a, b = spec.split("-", 1)
        if a == "":
            start, end = max(0, total_size - int(b)), total_size - 1
        elif b == "":
            start, end = int(a), total_size - 1
        else:
            start, end = int(a), min(int(b), total_size - 1)
    except ValueError:
        raise HTTPException(400, "invalid Range header")

    if start >= total_size or start > end:
        raise HTTPException(416, "range not satisfiable", headers={"Content-Range": f"bytes */{total_size}"})
    return start, end, True

async def _find_encrypted_child_by_name(parent_real: str, name: str, name_key: bytes):
    """Among parent_real's children tracked in encrypted_names, find the
    one whose DECRYPTED display name matches `name` (any type: this also
    catches a file/folder name clash across types, same as a real
    filesystem would). Real on-disk names are random, so nothing gives
    encrypted folders same-name overwrite/collision behavior "for free"
    the way a plain folder gets it from the underlying filesystem — this
    is what makes storage_upload/storage_mkdir replicate it manually."""
    rows = await asyncio.to_thread(db.list_encrypted_names_by_parent, parent_real)
    for row in rows:
        try:
            if encryption.decrypt_name(row["name_nonce"], row["encrypted_name"], name_key) == name:
                return row
        except encryption.CorruptCiphertext:
            continue
    return None

@router.get("/list")
async def storage_list(path: str = "/", auth: tuple[User, str] = Depends(security.require_login_with_token)):
    user, token_hash = auth
    real = resolve_scope(user, path)
    fek = _require_unlocked(real, token_hash)
    name_key = encryption.derive_name_key(fek) if fek is not None else None

    async def display_name(child_real: str, on_disk_name: str) -> str:
        # Inside an encrypted folder, filebrowser only ever sees an
        # opaque on-disk name (see api/encryption.py's generate_opaque_name)
        # — the real name lives encrypted in encrypted_names. Falls back
        # to the opaque name (rather than raising) on a missing/corrupt
        # row so one bad entry can't break an entire listing.
        if name_key is None:
            return on_disk_name
        meta = await asyncio.to_thread(db.get_encrypted_name, child_real)
        if meta is None:
            return on_disk_name
        try:
            return encryption.decrypt_name(meta["name_nonce"], meta["encrypted_name"], name_key)
        except encryption.CorruptCiphertext:
            return on_disk_name

    r = await fb_call("GET", "/api/resources", params={"path": real, "source": FB_SOURCE})
    async with r:
        if r.status != 200:
            raise HTTPException(r.status, "filebrowser list failed")
        data = await r.json()

    folders = []
    for f in data.get("folders", []):
        child_real = fb_child_path(real, f["name"])
        folders.append({
            "name": await display_name(child_real, f["name"]),
            "path": to_virtual(user, child_real), "type": "folder",
            # Whether this CHILD is itself an encrypted-folder root — exact
            # match, distinct from _require_unlocked's prefix match above,
            # which was about the folder being listed, not its children.
            "encrypted": security.get_encrypted_folder_marker(child_real) is not None,
        })

    files = []
    for f in data.get("files", []):
        child_real = fb_child_path(real, f["name"])
        size = f.get("size", 0)
        if fek is not None:
            # We're listing inside an unlocked encrypted folder — report
            # the true plaintext size, not filebrowser's on-disk size
            # (which is both larger, from encryption overhead, AND
            # rounded up to the filesystem's block size rather than
            # exact — our own DB is the authoritative source here).
            meta = await asyncio.to_thread(db.get_encrypted_file, child_real)
            if meta is not None:
                size = meta["plaintext_size"]
        files.append({
            "name": await display_name(child_real, f["name"]),
            "path": to_virtual(user, child_real), "type": "file",
            "size": size, "modified": f.get("modified"),
        })
    return {
        "path": to_virtual(user, real),
        # Whether the folder BEING LISTED is itself inside an encrypted
        # zone — distinct from each child folder's own "encrypted" flag
        # above. The frontend uses this to know a nested encrypted folder
        # can't be created here (storage_create_encrypted_folder enforces
        # the same rule server-side; this just lets the UI match it
        # instead of offering a button that will always 400).
        "encrypted": fek is not None,
        "items": folders + files,
    }

def _download_disposition(filename: str) -> str:
    filename = filename or "download"
    # HTTP headers are Latin-1 only, but filenames can be anything (e.g.
    # Korean) — RFC 5987 ascii fallback + UTF-8 filename* for real clients.
    ascii_name = filename.encode("ascii", "ignore").decode("ascii").strip() or "download"
    # inline, not attachment — lets a <video>/<audio> element play this
    # directly. The UI's own Download button still forces a save via its
    # <a download> attribute, independent of this header.
    return f'inline; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(filename)}'

@router.get("/download")
async def storage_download(
    path: str,
    range_header: str | None = Header(default=None, alias="Range"),
    auth: tuple[User, str] = Depends(security.require_login_with_token),
):
    user, token_hash = auth
    real = resolve_scope(user, path)
    fek = _require_unlocked(real, token_hash)

    if fek is None:
        disposition = _download_disposition(real.rsplit("/", 1)[-1])
        # Forwarding Range lets filebrowser answer with 206 Partial
        # Content — without it, a <video>/<audio> element can only ever
        # fetch the whole file from byte 0, so seeking never works and
        # playback can't start until enough of it has downloaded.
        fb_headers = {"Range": range_header} if range_header else {}
        r = await fb_call("GET", "/api/resources/download", params={"file": real, "source": FB_SOURCE}, headers=fb_headers)
        if r.status not in (200, 206):
            r.close()
            raise HTTPException(r.status, "filebrowser download failed")
        headers = {"Content-Disposition": disposition, "Accept-Ranges": "bytes"}
        # Lets the frontend show "X of Y" progress instead of just "X so
        # far" — StreamingResponse doesn't set this itself since it
        # doesn't know the total length, but filebrowser already told us.
        if content_length := r.headers.get("Content-Length"):
            headers["Content-Length"] = content_length
        if content_range := r.headers.get("Content-Range"):
            headers["Content-Range"] = content_range
        # aiohttp releases the connection back to the pool once iter_chunked hits EOF
        return StreamingResponse(
            r.content.iter_chunked(64 * 1024),
            status_code=r.status,
            media_type=r.headers.get("Content-Type", "application/octet-stream"),
            headers=headers,
        )

    # Encrypted file: unlike the plain path above, we can't blindly
    # forward Range to filebrowser — the requested plaintext range has to
    # be resolved against chunk boundaries first, which needs the exact
    # plaintext size and the file's nonce prefix. Both come from our own
    # DB (api/db.py's encrypted_files table), not filebrowser's stat —
    # filebrowser rounds reported size up to the filesystem block size,
    # not the exact byte count, which silently breaks range math.
    meta = await asyncio.to_thread(db.get_encrypted_file, real)
    if meta is None:
        raise HTTPException(500, "encrypted file metadata missing")
    plaintext_size, nonce_prefix = meta["plaintext_size"], meta["nonce_prefix"]

    # filebrowser only ever sees the opaque on-disk name, so it can't
    # guess a useful Content-Type or a friendly download filename — the
    # real name (and thus extension) is only known via encrypted_names.
    name_key = encryption.derive_name_key(fek)
    name_meta = await asyncio.to_thread(db.get_encrypted_name, real)
    real_name = None
    if name_meta is not None:
        try:
            real_name = encryption.decrypt_name(name_meta["name_nonce"], name_meta["encrypted_name"], name_key)
        except encryption.CorruptCiphertext:
            real_name = None
    display_name = real_name or real.rsplit("/", 1)[-1]
    disposition = _download_disposition(display_name)
    content_type = mimetypes.guess_type(display_name)[0] or "application/octet-stream"

    start, end, is_partial = _parse_range_header(range_header, plaintext_size)

    if plaintext_size == 0:
        headers = {"Content-Disposition": disposition, "Accept-Ranges": "bytes", "Content-Length": "0"}
        return StreamingResponse(iter([b""]), status_code=200, media_type=content_type, headers=headers)

    first_chunk = start // encryption.CHUNK_PT
    last_chunk = end // encryption.CHUNK_PT
    last_file_chunk = (plaintext_size - 1) // encryption.CHUNK_PT

    ct_start = first_chunk * encryption.CHUNK_CT
    if last_chunk == last_file_chunk:
        # Open-ended — sidesteps precisely computing the final (possibly
        # short) chunk's on-disk size; filebrowser just stops at EOF.
        ct_range = f"bytes={ct_start}-"
    else:
        ct_end = (last_chunk + 1) * encryption.CHUNK_CT - 1
        ct_range = f"bytes={ct_start}-{ct_end}"

    r = await fb_call("GET", "/api/resources/download", params={"file": real, "source": FB_SOURCE}, headers={"Range": ct_range})
    if r.status not in (200, 206):
        r.close()
        raise HTTPException(r.status, "filebrowser download failed")

    local_start = start - first_chunk * encryption.CHUNK_PT
    local_end = end - first_chunk * encryption.CHUNK_PT

    headers = {
        "Content-Disposition": disposition,
        "Accept-Ranges": "bytes",
        "Content-Length": str(end - start + 1),
    }
    if is_partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{plaintext_size}"

    return StreamingResponse(
        encryption.decrypting_range(r.content.iter_chunked(64 * 1024), fek, nonce_prefix, first_chunk, local_start, local_end),
        status_code=206 if is_partial else 200,
        media_type=content_type,
        headers=headers,
    )

UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MiB — keeps peak memory flat regardless of file size

@router.post("/upload")
async def storage_upload(
    path: str = "/", file: UploadFile = File(...),
    auth: tuple[User, str] = Depends(security.require_login_with_token),
):
    user, token_hash = auth
    real_dir = resolve_scope(user, path)
    fek = _require_unlocked(real_dir, token_hash)
    filename = safe_filename(file.filename)

    name_key = None
    existing_name_row = None
    if fek is not None:
        name_key = encryption.derive_name_key(fek)
        existing_name_row = await _find_encrypted_child_by_name(real_dir, filename, name_key)
        if existing_name_row is not None and existing_name_row["is_dir"]:
            raise HTTPException(400, "a folder with that name already exists here")
        # Reuse the existing opaque real path so this overwrites in
        # place — same behavior as a plain folder's upload (override the
        # existing file), rather than creating a duplicate-looking entry
        # every time the same name gets uploaded again.
        dest = existing_name_row["real_path"] if existing_name_row is not None else \
            real_dir.rstrip("/") + "/" + encryption.generate_opaque_name()
    else:
        dest = real_dir.rstrip("/") + "/" + filename

    total_bytes = 0

    async def plaintext_chunks():
        nonlocal total_bytes
        while chunk := await file.read(UPLOAD_CHUNK_SIZE):
            total_bytes += len(chunk)
            yield chunk

    nonce_prefix = encryption.generate_nonce_prefix() if fek is not None else None
    data = encryption.encrypting_chunks(plaintext_chunks(), fek, nonce_prefix) if fek is not None else plaintext_chunks()

    # retry=False: the chunk generator can only be consumed once, so a 401
    # mid-upload (token expiry) fails the upload rather than silently
    # resending an empty body — acceptable given filebrowser tokens are
    # long-lived and this is a prototype.
    r = await fb_call(
        "POST", "/api/resources",
        params={"path": dest, "source": FB_SOURCE, "override": "true"},
        data=data,
        retry=False,
    )
    async with r:
        if r.status not in (200, 201):
            raise HTTPException(r.status, "filebrowser upload failed")

    if fek is not None:
        # total_bytes is only known for certain once the read loop above
        # has fully drained (i.e. after fb_call returns) — this is why
        # it's recorded here rather than passed in upfront.
        await asyncio.to_thread(db.upsert_encrypted_file, dest, nonce_prefix, total_bytes)
        if existing_name_row is None:
            nonce, encrypted_name = encryption.encrypt_name(filename, name_key)
            await asyncio.to_thread(db.create_encrypted_name, dest, real_dir, False, nonce, encrypted_name)
    return {"ok": True, "path": to_virtual(user, dest)}

@router.post("/mkdir")
async def storage_mkdir(path: str, auth: tuple[User, str] = Depends(security.require_login_with_token)):
    user, token_hash = auth
    target = resolve_scope(user, path)
    parent_real, desired_name = target.rsplit("/", 1)
    parent_real = parent_real or "/"
    # Checked against the PARENT, not `target` — `target` doesn't exist
    # yet, so what matters is whether we're creating something inside an
    # encrypted zone, which is entirely a property of where it's going.
    fek = _require_unlocked(parent_real, token_hash)

    if fek is not None:
        name_key = encryption.derive_name_key(fek)
        if await _find_encrypted_child_by_name(parent_real, desired_name, name_key) is not None:
            raise HTTPException(409, "an item with that name already exists here")
        real = parent_real.rstrip("/") + "/" + encryption.generate_opaque_name()
    else:
        real = target

    r = await fb_call("POST", "/api/resources", params={"path": real, "source": FB_SOURCE, "isDir": "true"})
    async with r:
        if r.status not in (200, 201):
            raise HTTPException(r.status, "filebrowser mkdir failed")

    if fek is not None:
        nonce, encrypted_name = encryption.encrypt_name(desired_name, name_key)
        await asyncio.to_thread(db.create_encrypted_name, real, parent_real, True, nonce, encrypted_name)

    return {"ok": True, "path": to_virtual(user, real)}

@router.delete("/item")
async def storage_delete(path: str, auth: tuple[User, str] = Depends(security.require_login_with_token)):
    user, token_hash = auth
    real = resolve_scope(user, path)
    _require_unlocked(real, token_hash)
    # A member can never reach this path (resolve_scope confines them
    # under it), so this only ever fires for admin.
    if real == security.USERS_ROOT:
        raise HTTPException(400, "the users folder can't be deleted")
    # filebrowser's delete is recursive with no warning of its own — a
    # non-empty directory would just silently vanish along with everything
    # in it. Check first and refuse rather than risk that.
    list_r = await fb_call("GET", "/api/resources", params={"path": real, "source": FB_SOURCE})
    async with list_r:
        if list_r.status == 200:
            info = await list_r.json()
            if info.get("type") == "directory" and (info.get("files") or info.get("folders")):
                raise HTTPException(409, "folder is not empty")

    r = await fb_call("DELETE", "/api/resources", params={"path": real, "source": FB_SOURCE})
    async with r:
        if r.status not in (200, 204):
            raise HTTPException(r.status, "filebrowser delete failed")

    if await asyncio.to_thread(db.get_encrypted_folder, real) is not None:
        await asyncio.to_thread(db.delete_encrypted_folder, real)
    # No-ops unless `real` was an encrypted file/subfolder — a folder can
    # only ever be deleted while empty (checked above), so there's never
    # a recursive cleanup to do here, just this one row.
    await asyncio.to_thread(db.delete_encrypted_file, real)
    await asyncio.to_thread(db.delete_encrypted_name, real)
    return {"ok": True}


# ── Encrypted folders ──────────────────────────────────────────────────

class EncryptedFolderCreate(BaseModel):
    path: str
    passphrase: str

class UnlockBody(BaseModel):
    path: str
    passphrase: str

class LockBody(BaseModel):
    path: str

@router.post("/encrypted-folder")
async def storage_create_encrypted_folder(
    body: EncryptedFolderCreate,
    auth: tuple[User, str] = Depends(security.require_login_with_token),
):
    user, token_hash = auth
    real = resolve_scope(user, body.path)

    if security.find_enclosing_encrypted_folder(real) is not None:
        raise HTTPException(400, "already inside an encrypted folder — no nested encrypted zones")
    if len(body.passphrase) < 8:
        raise HTTPException(400, "passphrase must be at least 8 characters")

    # ignore_existing defaults False — 409s if anything's already there,
    # which is exactly what "new folders only" should enforce as a real
    # rule rather than just a convention nobody checks.
    await fb_mkdir(real)

    salt = secrets.token_bytes(16)
    fek = encryption.generate_fek()
    kek = encryption.derive_kek(body.passphrase, salt, ENCRYPT_KDF_N, ENCRYPT_KDF_R, ENCRYPT_KDF_P)
    wrap_nonce, wrapped_fek = encryption.wrap_fek(fek, kek)

    await asyncio.to_thread(
        db.create_encrypted_folder, real, user.id, salt,
        ENCRYPT_KDF_N, ENCRYPT_KDF_R, ENCRYPT_KDF_P, wrap_nonce, wrapped_fek,
    )
    # No reason to force an extra /storage/unlock round-trip right after
    # taking the passphrase fresh from this same request.
    security.unlock_folder(token_hash, real, fek)
    return {"ok": True, "path": to_virtual(user, real)}

@router.post("/unlock")
async def storage_unlock(body: UnlockBody, auth: tuple[User, str] = Depends(security.require_login_with_token)):
    user, token_hash = auth
    real = resolve_scope(user, body.path)
    root = security.find_enclosing_encrypted_folder(real)
    if root is None:
        raise HTTPException(404, "not an encrypted folder")

    # Reuses the same throttling as /auth/login, keyed by folder instead
    # of username — an unthrottled unlock endpoint would otherwise be a
    # scriptable passphrase-guessing oracle.
    lockout_key = f"{user.id}:{root['real_path']}"
    await security.check_login_lockout(lockout_key)

    kek = encryption.derive_kek(body.passphrase, root["salt"], root["kdf_n"], root["kdf_r"], root["kdf_p"])
    try:
        fek = encryption.unwrap_fek(root["wrap_nonce"], root["wrapped_fek"], kek)
    except InvalidTag:
        await security.record_failed_login(lockout_key)
        raise HTTPException(401, "incorrect passphrase")

    await security.clear_login_failures(lockout_key)
    security.unlock_folder(token_hash, root["real_path"], fek)
    return {"ok": True, "path": to_virtual(user, root["real_path"])}

@router.post("/lock")
async def storage_lock(body: LockBody, auth: tuple[User, str] = Depends(security.require_login_with_token)):
    user, token_hash = auth
    real = resolve_scope(user, body.path)
    root = security.find_enclosing_encrypted_folder(real)
    if root is not None:
        security.lock_folder(token_hash, root["real_path"])
    return {"ok": True}

# Deep-linkable folder URLs, e.g. /storage/users/alice — the frontend
# router reads the path itself to pick which folder to open, so this just
# serves the same app shell as "/". Registered last so it never shadows
# the literal /storage/list, /storage/download, etc. routes above
# (Starlette matches routes in registration order).
@router.get("/{subpath:path}", include_in_schema=False)
def storage_subpath():
    return FileResponse(FRONTEND / "index.html")
