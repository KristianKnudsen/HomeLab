import secrets
from typing import AsyncIterator

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from cryptography.hazmat.primitives import hashes

# ── Encrypted-folder file format ────────────────────────────────────────
#
# An encrypted file on disk is just a sequence of chunks — no header.
# (An earlier version of this put a small header, including the
# plaintext size, at the start of the file, and derived plaintext size
# arithmetically from FileBrowser's reported on-disk size. Scrapped: the
# real FileBrowser instance reports sizes rounded UP to the filesystem
# block size, not the exact byte count, which silently breaks that
# arithmetic — confirmed by testing against a live instance, not just
# the test suite's exact-size fakes. Metadata that needs to be exact
# belongs in our own DB, not derived from someone else's rounded stat.)
#
# Each chunk is CHUNK_PT plaintext bytes (matching api/main.py's own
# UPLOAD_CHUNK_SIZE) encrypted with AES-256-GCM, stored on disk as
# ciphertext || 16-byte tag (CHUNK_CT bytes; GCM adds no padding, so
# ciphertext is exactly CHUNK_PT bytes except for a file's final chunk,
# which may be shorter).
#
# Nonce per chunk = nonce_prefix (8 bytes, drawn once per file, stored in
# api/db.py's encrypted_files table) || chunk_index (4 bytes, big
# endian). Every file in a folder shares that folder's File Encryption
# Key (FEK), so nonce uniqueness must hold globally across every chunk of
# every file ever encrypted under that FEK, not just within one file —
# the chunk_index guarantees intra-file uniqueness, the random 8-byte
# prefix keeps cross-file collisions astronomically unlikely (birthday
# bound ~2.7e-8 even at 1,000,000 files under one FEK).

NONCE_PREFIX_SIZE = 8
CHUNK_PT = 1024 * 1024  # 1 MiB, matches api/main.py's UPLOAD_CHUNK_SIZE
TAG_SIZE = 16
CHUNK_CT = CHUNK_PT + TAG_SIZE


class CorruptCiphertext(Exception):
    """A chunk failed GCM tag verification — corruption, or a wrong FEK."""


def generate_fek() -> bytes:
    return secrets.token_bytes(32)


def generate_nonce_prefix() -> bytes:
    return secrets.token_bytes(NONCE_PREFIX_SIZE)


def derive_kek(passphrase: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(passphrase.encode("utf-8"))


def wrap_fek(fek: bytes, kek: bytes) -> tuple[bytes, bytes]:
    """Returns (wrap_nonce, wrapped_fek). Safe to draw a fresh nonce every
    call — a folder's FEK is wrapped exactly once, ever."""
    nonce = secrets.token_bytes(12)
    wrapped = AESGCM(kek).encrypt(nonce, fek, None)
    return nonce, wrapped


def unwrap_fek(wrap_nonce: bytes, wrapped_fek: bytes, kek: bytes) -> bytes:
    """Raises cryptography.exceptions.InvalidTag on a wrong passphrase —
    callers should catch that and turn it into a 401, not let it 500."""
    return AESGCM(kek).decrypt(wrap_nonce, wrapped_fek, None)


# ── Names ────────────────────────────────────────────────────────────
#
# Inside an encrypted folder, filebrowser only ever sees an opaque
# generated name — the real name (and extension) is encrypted and stored
# in api/db.py's encrypted_names table, keyed by the opaque real path.
#
# Name encryption uses a key *derived* from the FEK (via HKDF), not the
# FEK directly — the FEK's own nonce space is a deterministic 8-byte
# prefix + 4-byte chunk counter (see below), while name nonces are drawn
# fully random each time; domain-separating the key removes any need to
# reason about whether those two nonce-generation schemes could ever
# collide under the same key, even though the odds would already be
# vanishing (see the module comment on chunk nonces).

_NAME_KEY_INFO = b"asuswrt-encrypted-folder-name-key-v1"

def derive_name_key(fek: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_NAME_KEY_INFO).derive(fek)


def generate_opaque_name() -> str:
    """The on-disk name for anything inside an encrypted folder — reveals
    nothing about the real name, extension, or whether it's a file or a
    directory."""
    return secrets.token_hex(16)


def encrypt_name(name: str, name_key: bytes) -> tuple[bytes, bytes]:
    """Returns (nonce, encrypted_name)."""
    nonce = secrets.token_bytes(12)
    return nonce, AESGCM(name_key).encrypt(nonce, name.encode("utf-8"), None)


def decrypt_name(nonce: bytes, encrypted_name: bytes, name_key: bytes) -> str:
    """Raises CorruptCiphertext on tag failure (wrong key or corruption) —
    callers should fail open to *something* displayable (e.g. the opaque
    on-disk name) rather than let one bad row break an entire listing."""
    try:
        return AESGCM(name_key).decrypt(nonce, encrypted_name, None).decode("utf-8")
    except InvalidTag:
        raise CorruptCiphertext("name tag verification failed")


def _chunk_nonce(nonce_prefix: bytes, chunk_index: int) -> bytes:
    return nonce_prefix + chunk_index.to_bytes(4, "big")


async def encrypting_chunks(plaintext_chunks: AsyncIterator[bytes], fek: bytes, nonce_prefix: bytes) -> AsyncIterator[bytes]:
    """Wraps an existing plaintext-chunk generator (e.g. storage_upload's
    UploadFile.read(CHUNK_PT) loop) into one that yields each chunk
    encrypted. Preserves the caller's flat peak-memory streaming —
    nothing here buffers more than one chunk. The caller is responsible
    for generating nonce_prefix (fresh per file) and persisting it (along
    with the total plaintext byte count, which the caller already knows
    from its own read loop) to api/db.py's encrypted_files table."""
    index = 0
    async for chunk in plaintext_chunks:
        yield AESGCM(fek).encrypt(_chunk_nonce(nonce_prefix, index), chunk, None)
        index += 1


async def decrypting_range(
    ciphertext_stream: AsyncIterator[bytes],
    fek: bytes,
    nonce_prefix: bytes,
    first_chunk_index: int,
    local_start: int,
    local_end: int,
) -> AsyncIterator[bytes]:
    """ciphertext_stream must yield exactly the on-disk chunk records
    (each CHUNK_CT bytes, except possibly a shorter final one) starting at
    first_chunk_index. Handles arbitrarily-sized reads from the
    underlying HTTP stream by buffering up to one full chunk record
    before decrypting it, so it doesn't assume the transport delivers
    CHUNK_CT-sized pieces.

    Yields plaintext trimmed to [local_start, local_end] inclusive, where
    both are byte offsets relative to the start of first_chunk_index's
    plaintext (i.e. already adjusted by the caller from absolute file
    offsets — see storage_download's Range-mapping step).
    """
    buf = bytearray()
    chunk_index = first_chunk_index
    consumed = 0  # plaintext bytes yielded so far, relative to local_start's chunk

    async def decrypt_and_slice(record: bytes) -> bytes:
        nonlocal chunk_index, consumed
        try:
            plaintext = AESGCM(fek).decrypt(_chunk_nonce(nonce_prefix, chunk_index), record, None)
        except InvalidTag:
            raise CorruptCiphertext(f"tag verification failed on chunk {chunk_index}")
        chunk_start = consumed
        consumed += len(plaintext)
        chunk_index += 1

        slice_start = max(0, local_start - chunk_start)
        slice_end = min(len(plaintext) - 1, local_end - chunk_start)
        if slice_start > slice_end:
            return b""
        return plaintext[slice_start:slice_end + 1]

    async for piece in ciphertext_stream:
        buf.extend(piece)
        while len(buf) >= CHUNK_CT:
            record = bytes(buf[:CHUNK_CT])
            del buf[:CHUNK_CT]
            out = await decrypt_and_slice(record)
            if out:
                yield out

    if buf:
        out = await decrypt_and_slice(bytes(buf))
        if out:
            yield out
