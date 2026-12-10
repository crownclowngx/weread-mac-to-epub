"""WR721 容器解密（纯 Python 实现，零外部依赖、零网络）。

算法（详见 docs/wr721-algorithm.md）：
  encryptKey(24字符base64) → base64解码16B信封密文
  vid 十进制字符串循环填充32B → 前16B/后16B 作 key/IV → AES-128-CBC 解出密码
  密码循环填充16B → AES-128-CBC(零IV) 解密容器密文（PKCS7）
"""
import base64
import hashlib

# ---------------------------------------------------------------- AES 基础


def _gf_mul(a: int, b: int) -> int:
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return r


def _gf_pow(a: int, n: int) -> int:
    r = 1
    while n:
        if n & 1:
            r = _gf_mul(r, a)
        a = _gf_mul(a, a)
        n >>= 1
    return r


def _rotl8(x: int, s: int) -> int:
    return ((x << s) | (x >> (8 - s))) & 0xFF


def _build_sboxes():
    sbox = [0] * 256
    inv = [0] * 256
    for i in range(256):
        inv_i = 0 if i == 0 else _gf_pow(i, 254)
        s = (inv_i ^ _rotl8(inv_i, 1) ^ _rotl8(inv_i, 2)
             ^ _rotl8(inv_i, 3) ^ _rotl8(inv_i, 4) ^ 0x63)
        sbox[i] = s
        inv[s] = i
    return sbox, inv


SBOX, INV_SBOX = _build_sboxes()


def _expand_key(key: bytes):
    if len(key) != 16:
        raise ValueError(f"AES-128 key must be 16 bytes, got {len(key)}")
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    rcon = 1
    for i in range(4, 44):
        temp = list(w[i - 1])
        if i % 4 == 0:
            temp = temp[1:] + temp[:1]
            temp = [SBOX[b] for b in temp]
            temp[0] ^= rcon
            rcon = _gf_mul(rcon, 2)
        w.append([w[i - 4][j] ^ temp[j] for j in range(4)])
    return [sum(w[4 * r:4 * r + 4], []) for r in range(11)]


def _inv_shift_rows(state):
    out = [0] * 16
    for c in range(4):
        for r in range(4):
            out[r + 4 * c] = state[r + 4 * ((c - r) % 4)]
    return out


def _inv_mix_columns(state):
    out = list(state)
    for c in range(4):
        a = state[4 * c:4 * c + 4]
        out[4 * c + 0] = (_gf_mul(a[0], 14) ^ _gf_mul(a[1], 11)
                          ^ _gf_mul(a[2], 13) ^ _gf_mul(a[3], 9))
        out[4 * c + 1] = (_gf_mul(a[0], 9) ^ _gf_mul(a[1], 14)
                          ^ _gf_mul(a[2], 11) ^ _gf_mul(a[3], 13))
        out[4 * c + 2] = (_gf_mul(a[0], 13) ^ _gf_mul(a[1], 9)
                          ^ _gf_mul(a[2], 14) ^ _gf_mul(a[3], 11))
        out[4 * c + 3] = (_gf_mul(a[0], 11) ^ _gf_mul(a[1], 13)
                          ^ _gf_mul(a[2], 9) ^ _gf_mul(a[3], 14))
    return out


def _decrypt_block(block: bytes, round_keys) -> bytes:
    state = [b ^ k for b, k in zip(block, round_keys[10])]
    for rnd in range(9, 0, -1):
        state = _inv_shift_rows(state)
        state = [INV_SBOX[b] for b in state]
        state = [b ^ k for b, k in zip(state, round_keys[rnd])]
        state = _inv_mix_columns(state)
    state = _inv_shift_rows(state)
    state = [INV_SBOX[b] for b in state]
    state = [b ^ k for b, k in zip(state, round_keys[0])]
    return bytes(state)


def aes128_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    if len(data) % 16 != 0:
        raise ValueError(f"ciphertext not block-aligned: {len(data)}")
    if len(iv) != 16:
        raise ValueError("iv must be 16 bytes")
    rks = _expand_key(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(data), 16):
        block = data[i:i + 16]
        plain = _decrypt_block(block, rks)
        out.extend(b ^ p for b, p in zip(plain, prev))
        prev = block
    return bytes(out)


def strip_pkcs7(data: bytes) -> bytes:
    if data:
        n = data[-1]
        if 1 <= n <= 16 and data.endswith(bytes([n]) * n):
            return data[:-n]
    return data


# ------------------------------------------------------------- WR721 容器

MAGIC = b"WR721KEY"
HEADER_LEN = 32


def vid_key_iv(vid: str):
    raw = vid.encode()
    mat = (raw * (32 // len(raw) + 1))[:32]
    return mat[:16], mat[16:32]


def derive_password(encrypt_key_b64: str, vid: str) -> bytes:
    blob = base64.b64decode(encrypt_key_b64)
    key, iv = vid_key_iv(vid)
    return strip_pkcs7(aes128_cbc_decrypt(key, iv, blob))


def file_key_from_password(password: bytes) -> bytes:
    if not password:
        raise ValueError("empty password")
    return (password * (16 // len(password) + 1))[:16]


def is_wr721(data: bytes) -> bool:
    return data[:8] == MAGIC


def header_encrypt_key(data: bytes) -> str:
    return data[8:HEADER_LEN].decode("ascii")


def decrypt_container(data: bytes, vid: str, password_cache=None) -> bytes:
    """解密一个完整的 WR721 文件（含 32 字节 header）。"""
    if not is_wr721(data):
        raise ValueError("not a WR721 container")
    ekey = header_encrypt_key(data)
    if password_cache is not None and ekey in password_cache:
        pwd = password_cache[ekey]
    else:
        pwd = derive_password(ekey, vid)
        if password_cache is not None:
            password_cache[ekey] = pwd
    return strip_pkcs7(
        aes128_cbc_decrypt(file_key_from_password(pwd), b"\0" * 16,
                           data[HEADER_LEN:]))


def selftest() -> bool:
    # FIPS-197 C.1 AES-128 测试向量
    key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    ct = bytes.fromhex("69c4e0d86a7b0430d8cdb78070b4c55a")
    pt = aes128_cbc_decrypt(key, b"\0" * 16, ct)
    ok = pt == bytes.fromhex("00112233445566778899aabbccddeeff")
    # CBC 链接向量（两块的自我一致性）
    two = ct + ct
    out2 = aes128_cbc_decrypt(key, b"\0" * 16, two)
    ok = ok and out2[:16] == pt and out2[16:] != pt
    return ok


if __name__ == "__main__":
    print("AES selftest:", "PASS" if selftest() else "FAIL")
