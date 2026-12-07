"""Secrets at rest (SSH private keys, cloud tokens): encrypted with a key that lives apart from the data.

Stdlib has no AES, so this is encrypt-then-MAC built only from HMAC-SHA256: the keystream is HMAC(enc, nonce|counter)
(a PRF in counter mode) and the tag is HMAC(mac, 'v1'|nonce|ciphertext). Format: 'v1:' + base64(nonce16 | ct | tag32).
The master key comes from CODERUNNER_SECRET_KEY (64 hex chars) or CONF/.vault-key, created on first use (owner-only).
"""
import base64
import hashlib
import hmac
import os
import secrets

from . import config

PREFIX = 'v1:'


def _master():
    env = os.environ.get('CODERUNNER_SECRET_KEY', '').strip()
    if env:
        try:
            k = bytes.fromhex(env)
        except ValueError:
            k = b''
        if len(k) != 32:
            raise RuntimeError('CODERUNNER_SECRET_KEY must be 64 hex characters (32 bytes)')
        return k
    path = os.path.join(config.CONF, '.vault-key')
    try:
        with open(path, encoding='ascii') as f:
            return bytes.fromhex(f.read().strip())
    except FileNotFoundError:
        pass
    os.makedirs(config.CONF, exist_ok=True)
    k = secrets.token_bytes(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='ascii') as f:
        config._owner_only(fd)
        f.write(k.hex())
    return k


def _keys():
    m = _master()
    return hmac.new(m, b'shiplane-enc', hashlib.sha256).digest(), hmac.new(m, b'shiplane-mac', hashlib.sha256).digest()


def _stream(enc, nonce, n):
    out = bytearray()
    for i in range((n + 31) // 32):
        out += hmac.new(enc, nonce + i.to_bytes(8, 'big'), hashlib.sha256).digest()
    return bytes(out[:n])


def encrypt(text):
    enc, mac = _keys()
    nonce = secrets.token_bytes(16)
    data = str(text).encode('utf-8')
    ct = bytes(a ^ b for a, b in zip(data, _stream(enc, nonce, len(data))))
    tag = hmac.new(mac, b'v1' + nonce + ct, hashlib.sha256).digest()
    return PREFIX + base64.b64encode(nonce + ct + tag).decode('ascii')


def decrypt(blob):
    if not isinstance(blob, str) or not blob.startswith(PREFIX):
        raise ValueError('not a vault secret')
    raw = base64.b64decode(blob[len(PREFIX):])
    if len(raw) < 48:
        raise ValueError('vault secret is damaged')
    nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
    enc, mac = _keys()
    if not hmac.compare_digest(tag, hmac.new(mac, b'v1' + nonce + ct, hashlib.sha256).digest()):
        raise ValueError('vault secret is damaged or the vault key changed')
    return bytes(a ^ b for a, b in zip(ct, _stream(enc, nonce, len(ct)))).decode('utf-8')
