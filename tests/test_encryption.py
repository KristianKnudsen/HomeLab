"""Pure crypto unit tests for api/encryption.py — no HTTP, no DB, no
mocked filebrowser. These exist because a bug here (nonce reuse, an
off-by-one in the Range-to-chunk mapping) would silently corrupt or
misdecrypt data rather than raise anything obvious, so the arithmetic
gets checked directly against known values.

Note: plaintext size and nonce_prefix are NOT derived from anything on
disk (see api/encryption.py's module comment — an earlier version tried
deriving plaintext size from filebrowser's reported disk size, which
turned out to be rounded up to the filesystem block size on a real
instance, not exact). They're supplied directly here, the same way
api/storage.py supplies them from api/db.py's encrypted_files table.
"""
import os

import pytest
from cryptography.exceptions import InvalidTag

from api import encryption as enc

pytestmark = pytest.mark.anyio


async def achunks(data: bytes, size: int):
    for i in range(0, len(data), size):
        yield data[i:i + size]


async def collect(agen):
    out = bytearray()
    async for piece in agen:
        out.extend(piece)
    return bytes(out)


@pytest.fixture()
def fek():
    return enc.generate_fek()


@pytest.fixture()
def nonce_prefix():
    return enc.generate_nonce_prefix()


async def _encrypt(plaintext: bytes, fek: bytes, nonce_prefix: bytes) -> bytes:
    return await collect(enc.encrypting_chunks(achunks(plaintext, enc.CHUNK_PT), fek, nonce_prefix))


@pytest.mark.parametrize("size", [
    0,                          # empty file
    1,                          # smaller than one chunk
    enc.CHUNK_PT - 1,           # just under one chunk
    enc.CHUNK_PT,               # exactly one chunk
    enc.CHUNK_PT + 1,           # just over one chunk
    int(enc.CHUNK_PT * 2.5),    # multiple chunks, short final chunk
])
async def test_ciphertext_size_matches_expected_overhead(fek, nonce_prefix, size):
    plaintext = os.urandom(size)
    ciphertext = await _encrypt(plaintext, fek, nonce_prefix)
    full_chunks, remainder = divmod(size, enc.CHUNK_PT)
    num_chunks = full_chunks + (1 if remainder else 0)
    # No header anymore — just one 16-byte GCM tag of overhead per chunk.
    assert len(ciphertext) == size + num_chunks * enc.TAG_SIZE


async def test_full_download_round_trip(fek, nonce_prefix):
    plaintext = os.urandom(int(enc.CHUNK_PT * 2.5))
    ciphertext = await _encrypt(plaintext, fek, nonce_prefix)

    out = await collect(enc.decrypting_range(achunks(ciphertext, 64 * 1024), fek, nonce_prefix, 0, 0, len(plaintext) - 1))
    assert out == plaintext


async def test_range_wholly_inside_first_chunk(fek, nonce_prefix):
    plaintext = os.urandom(enc.CHUNK_PT)
    ciphertext = await _encrypt(plaintext, fek, nonce_prefix)

    out = await collect(enc.decrypting_range(achunks(ciphertext, 4096), fek, nonce_prefix, 0, 100, 200))
    assert out == plaintext[100:201]


async def test_range_straddling_a_chunk_boundary(fek, nonce_prefix):
    # The main source of off-by-one bugs — a range that starts in one
    # chunk and ends in the next.
    plaintext = os.urandom(enc.CHUNK_PT * 2)
    ciphertext = await _encrypt(plaintext, fek, nonce_prefix)

    start, end = enc.CHUNK_PT - 10, enc.CHUNK_PT + 10
    out = await collect(enc.decrypting_range(achunks(ciphertext, 8192), fek, nonce_prefix, 0, start, end))
    assert out == plaintext[start:end + 1]


async def test_range_into_the_final_short_chunk(fek, nonce_prefix):
    size = int(enc.CHUNK_PT * 2.5)
    plaintext = os.urandom(size)
    ciphertext = await _encrypt(plaintext, fek, nonce_prefix)

    last_chunk_index = (size - 1) // enc.CHUNK_PT
    last_chunk_ct_start = last_chunk_index * enc.CHUNK_CT
    body = ciphertext[last_chunk_ct_start:]

    local_start = size - last_chunk_index * enc.CHUNK_PT - 5
    local_end = size - 1 - last_chunk_index * enc.CHUNK_PT
    out = await collect(enc.decrypting_range(achunks(body, 4096), fek, nonce_prefix, last_chunk_index, local_start, local_end))
    assert out == plaintext[size - 5:size]


async def test_wrong_fek_fails_loudly_not_silently(fek, nonce_prefix):
    plaintext = os.urandom(enc.CHUNK_PT)
    ciphertext = await _encrypt(plaintext, fek, nonce_prefix)

    wrong_fek = enc.generate_fek()
    with pytest.raises(enc.CorruptCiphertext):
        await collect(enc.decrypting_range(achunks(ciphertext, 4096), wrong_fek, nonce_prefix, 0, 0, 99))


async def test_wrong_nonce_prefix_fails_loudly(fek, nonce_prefix):
    plaintext = os.urandom(enc.CHUNK_PT)
    ciphertext = await _encrypt(plaintext, fek, nonce_prefix)

    wrong_prefix = enc.generate_nonce_prefix()
    with pytest.raises(enc.CorruptCiphertext):
        await collect(enc.decrypting_range(achunks(ciphertext, 4096), fek, wrong_prefix, 0, 0, 99))


def test_fek_wrap_unwrap_round_trip():
    salt = os.urandom(16)
    n, r, p = 2 ** 14, 8, 1  # small N — fast in tests, param values themselves aren't under test here
    kek = enc.derive_kek("correct horse battery staple", salt, n, r, p)
    fek_value = enc.generate_fek()

    nonce, wrapped = enc.wrap_fek(fek_value, kek)
    assert enc.unwrap_fek(nonce, wrapped, kek) == fek_value


def test_fek_unwrap_fails_on_wrong_passphrase():
    salt = os.urandom(16)
    n, r, p = 2 ** 14, 8, 1
    kek = enc.derive_kek("the real passphrase", salt, n, r, p)
    wrong_kek = enc.derive_kek("a guess", salt, n, r, p)
    nonce, wrapped = enc.wrap_fek(enc.generate_fek(), kek)

    with pytest.raises(InvalidTag):
        enc.unwrap_fek(nonce, wrapped, wrong_kek)
