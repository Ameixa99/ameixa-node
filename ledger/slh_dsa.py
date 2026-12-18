"""SLH-DSA-SHAKE (FIPS 205), the hash-based signature used for the rescue key of v2 addresses.
Checked against the official NIST ACVP vectors for SHAKE-128s and SHAKE-128f: key generation,
deterministic signing and verification."""
import hashlib
import os

WOTS_HASH, WOTS_PK, TREE, FORS_TREE, FORS_ROOTS, WOTS_PRF, FORS_PRF = range(7)


class Params:
    def __init__(self, nome, n, h, d, a, k, lg_w, m):
        self.nome, self.n, self.h, self.d, self.a, self.k, self.lg_w, self.m = nome, n, h, d, a, k, lg_w, m
        self.hp = h // d
        self.w = 1 << lg_w
        self.len1 = -(-8 * n // lg_w)
        # len2 = floor(log2(len1*(w-1))/lg_w)+1
        v = self.len1 * (self.w - 1)
        bits = v.bit_length() - 1 if v & (v - 1) == 0 else v.bit_length() - 1
        # floor(log2(v)) = bit_length-1
        self.len2 = (v.bit_length() - 1) // lg_w + 1
        self.len = self.len1 + self.len2

    def tamanho_assinatura(self):
        return self.n + self.k * (self.a + 1) * self.n + self.d * (self.len + self.hp) * self.n


P128S = Params("SLH-DSA-SHAKE-128s", 16, 63, 7, 12, 14, 4, 30)
P128F = Params("SLH-DSA-SHAKE-128f", 16, 66, 22, 6, 33, 4, 34)

_shake = hashlib.shake_256


class Adrs:
    __slots__ = ("b",)

    def __init__(self, b=None):
        self.b = bytearray(32) if b is None else bytearray(b)

    def copy(self):
        return Adrs(self.b)

    def set_layer(self, v): self.b[0:4] = v.to_bytes(4, "big")
    def set_tree(self, v): self.b[4:16] = v.to_bytes(12, "big")
    def set_type_clear(self, t):
        self.b[16:20] = t.to_bytes(4, "big"); self.b[20:32] = bytes(12)
    def set_kp(self, v): self.b[20:24] = v.to_bytes(4, "big")
    def get_kp(self): return int.from_bytes(self.b[20:24], "big")
    def set_chain(self, v): self.b[24:28] = v.to_bytes(4, "big")
    def set_height(self, v): self.b[24:28] = v.to_bytes(4, "big")
    def set_hash(self, v): self.b[28:32] = v.to_bytes(4, "big")
    def set_index(self, v): self.b[28:32] = v.to_bytes(4, "big")
    def get_index(self): return int.from_bytes(self.b[28:32], "big")


def F(p, pk_seed, adrs, m1): return _shake(pk_seed + bytes(adrs.b) + m1).digest(p.n)
def H(p, pk_seed, adrs, m2): return _shake(pk_seed + bytes(adrs.b) + m2).digest(p.n)
def T(p, pk_seed, adrs, m): return _shake(pk_seed + bytes(adrs.b) + m).digest(p.n)
def PRF(p, pk_seed, sk_seed, adrs): return _shake(pk_seed + bytes(adrs.b) + sk_seed).digest(p.n)


def base_2b(x, b, out_len):
    i = bits = total = 0
    out = []
    for _ in range(out_len):
        while bits < b:
            total = (total << 8) + x[i]
            i += 1
            bits += 8
        bits -= b
        out.append((total >> bits) & ((1 << b) - 1))
        total &= (1 << bits) - 1
    return out


# ---------- WOTS+ ----------
def chain(p, x, i, s, pk_seed, adrs):
    tmp = x
    for j in range(i, i + s):
        adrs.set_hash(j)
        tmp = F(p, pk_seed, adrs, tmp)
    return tmp


def wots_pkgen(p, sk_seed, pk_seed, adrs):
    sk_adrs = adrs.copy()
    sk_adrs.set_type_clear(WOTS_PRF)
    sk_adrs.set_kp(adrs.get_kp())
    tmp = []
    for i in range(p.len):
        sk_adrs.set_chain(i)
        sk = PRF(p, pk_seed, sk_seed, sk_adrs)
        adrs.set_chain(i)
        tmp.append(chain(p, sk, 0, p.w - 1, pk_seed, adrs))
    pk_adrs = adrs.copy()
    pk_adrs.set_type_clear(WOTS_PK)
    pk_adrs.set_kp(adrs.get_kp())
    return T(p, pk_seed, pk_adrs, b"".join(tmp))


def _wots_msg(p, m):
    msg = base_2b(m, p.lg_w, p.len1)
    csum = sum(p.w - 1 - v for v in msg)
    csum <<= (8 - ((p.len2 * p.lg_w) % 8)) % 8
    nbytes = -(-p.len2 * p.lg_w // 8)
    return msg + base_2b(csum.to_bytes(nbytes, "big"), p.lg_w, p.len2)


def wots_sign(p, m, sk_seed, pk_seed, adrs):
    msg = _wots_msg(p, m)
    sk_adrs = adrs.copy()
    sk_adrs.set_type_clear(WOTS_PRF)
    sk_adrs.set_kp(adrs.get_kp())
    sig = []
    for i in range(p.len):
        sk_adrs.set_chain(i)
        sk = PRF(p, pk_seed, sk_seed, sk_adrs)
        adrs.set_chain(i)
        sig.append(chain(p, sk, 0, msg[i], pk_seed, adrs))
    return sig


def wots_pk_from_sig(p, sig, m, pk_seed, adrs):
    msg = _wots_msg(p, m)
    tmp = []
    for i in range(p.len):
        adrs.set_chain(i)
        tmp.append(chain(p, sig[i], msg[i], p.w - 1 - msg[i], pk_seed, adrs))
    pk_adrs = adrs.copy()
    pk_adrs.set_type_clear(WOTS_PK)
    pk_adrs.set_kp(adrs.get_kp())
    return T(p, pk_seed, pk_adrs, b"".join(tmp))


# ---------- XMSS ----------
def xmss_node(p, sk_seed, i, z, pk_seed, adrs):
    if z == 0:
        adrs.set_type_clear(WOTS_HASH)
        adrs.set_kp(i)
        return wots_pkgen(p, sk_seed, pk_seed, adrs)
    l = xmss_node(p, sk_seed, 2 * i, z - 1, pk_seed, adrs)
    r = xmss_node(p, sk_seed, 2 * i + 1, z - 1, pk_seed, adrs)
    adrs.set_type_clear(TREE)
    adrs.set_height(z)
    adrs.set_index(i)
    return H(p, pk_seed, adrs, l + r)


def xmss_sign(p, m, sk_seed, idx, pk_seed, adrs):
    auth = []
    for j in range(p.hp):
        k = (idx >> j) ^ 1
        auth.append(xmss_node(p, sk_seed, k, j, pk_seed, adrs))
    adrs.set_type_clear(WOTS_HASH)
    adrs.set_kp(idx)
    return wots_sign(p, m, sk_seed, pk_seed, adrs), auth


def xmss_pk_from_sig(p, idx, sig_x, m, pk_seed, adrs):
    wsig, auth = sig_x
    adrs.set_type_clear(WOTS_HASH)
    adrs.set_kp(idx)
    node = wots_pk_from_sig(p, wsig, m, pk_seed, adrs)
    adrs.set_type_clear(TREE)
    adrs.set_index(idx)
    for k in range(p.hp):
        adrs.set_height(k + 1)
        if (idx >> k) % 2 == 0:
            adrs.set_index(adrs.get_index() // 2)
            node = H(p, pk_seed, adrs, node + auth[k])
        else:
            adrs.set_index((adrs.get_index() - 1) // 2)
            node = H(p, pk_seed, adrs, auth[k] + node)
    return node


# ---------- hypertree ----------
def ht_sign(p, m, sk_seed, pk_seed, idx_tree, idx_leaf):
    adrs = Adrs()
    adrs.set_tree(idx_tree)
    sig = xmss_sign(p, m, sk_seed, idx_leaf, pk_seed, adrs)
    out = [sig]
    root = xmss_pk_from_sig(p, idx_leaf, sig, m, pk_seed, adrs)
    for j in range(1, p.d):
        idx_leaf = idx_tree % (1 << p.hp)
        idx_tree >>= p.hp
        adrs.set_layer(j)
        adrs.set_tree(idx_tree)
        sig = xmss_sign(p, root, sk_seed, idx_leaf, pk_seed, adrs)
        out.append(sig)
        if j < p.d - 1:
            root = xmss_pk_from_sig(p, idx_leaf, sig, root, pk_seed, adrs)
    return out


def ht_verify(p, m, sig_ht, pk_seed, idx_tree, idx_leaf, pk_root):
    adrs = Adrs()
    adrs.set_tree(idx_tree)
    node = xmss_pk_from_sig(p, idx_leaf, sig_ht[0], m, pk_seed, adrs)
    for j in range(1, p.d):
        idx_leaf = idx_tree % (1 << p.hp)
        idx_tree >>= p.hp
        adrs.set_layer(j)
        adrs.set_tree(idx_tree)
        node = xmss_pk_from_sig(p, idx_leaf, sig_ht[j], node, pk_seed, adrs)
    return node == pk_root


# ---------- FORS ----------
def fors_sk(p, sk_seed, pk_seed, adrs, idx):
    sk_adrs = adrs.copy()
    sk_adrs.set_type_clear(FORS_PRF)
    sk_adrs.set_kp(adrs.get_kp())
    sk_adrs.set_height(0)
    sk_adrs.set_index(idx)
    return PRF(p, pk_seed, sk_seed, sk_adrs)


def fors_node(p, sk_seed, i, z, pk_seed, adrs):
    if z == 0:
        sk = fors_sk(p, sk_seed, pk_seed, adrs, i)
        adrs.set_height(0)
        adrs.set_index(i)
        return F(p, pk_seed, adrs, sk)
    l = fors_node(p, sk_seed, 2 * i, z - 1, pk_seed, adrs)
    r = fors_node(p, sk_seed, 2 * i + 1, z - 1, pk_seed, adrs)
    adrs.set_height(z)
    adrs.set_index(i)
    return H(p, pk_seed, adrs, l + r)


def fors_sign(p, md, sk_seed, pk_seed, adrs):
    ind = base_2b(md, p.a, p.k)
    out = []
    for i in range(p.k):
        sk = fors_sk(p, sk_seed, pk_seed, adrs, (i << p.a) + ind[i])
        auth = []
        for j in range(p.a):
            s = (ind[i] >> j) ^ 1
            auth.append(fors_node(p, sk_seed, (i << (p.a - j)) + s, j, pk_seed, adrs))
        out.append((sk, auth))
    return out


def fors_pk_from_sig(p, sig, md, pk_seed, adrs):
    ind = base_2b(md, p.a, p.k)
    roots = []
    for i in range(p.k):
        sk, auth = sig[i]
        adrs.set_height(0)
        adrs.set_index((i << p.a) + ind[i])
        node = F(p, pk_seed, adrs, sk)
        for j in range(p.a):
            adrs.set_height(j + 1)
            if (ind[i] >> j) % 2 == 0:
                adrs.set_index(adrs.get_index() // 2)
                node = H(p, pk_seed, adrs, node + auth[j])
            else:
                adrs.set_index((adrs.get_index() - 1) // 2)
                node = H(p, pk_seed, adrs, auth[j] + node)
        roots.append(node)
    pk_adrs = adrs.copy()
    pk_adrs.set_type_clear(FORS_ROOTS)
    pk_adrs.set_kp(adrs.get_kp())
    return T(p, pk_seed, pk_adrs, b"".join(roots))


# ---------- API ----------
def keygen(p, seed=None):
    seed = seed or os.urandom(3 * p.n)
    sk_seed, sk_prf, pk_seed = seed[:p.n], seed[p.n:2 * p.n], seed[2 * p.n:3 * p.n]
    adrs = Adrs()
    adrs.set_layer(p.d - 1)
    root = xmss_node(p, sk_seed, 0, p.hp, pk_seed, adrs)
    return (sk_seed, sk_prf, pk_seed, root), (pk_seed, root)


def _digest_split(p, digest):
    a = -(-p.k * p.a // 8)
    b = -(-(p.h - p.h // p.d) // 8)
    c = -(-p.h // (8 * p.d))
    md = digest[:a]
    idx_tree = int.from_bytes(digest[a:a + b], "big") % (1 << (p.h - p.h // p.d))
    idx_leaf = int.from_bytes(digest[a + b:a + b + c], "big") % (1 << p.hp)
    return md, idx_tree, idx_leaf


def sign(p, msg, sk, opt_rand=None):
    sk_seed, sk_prf, pk_seed, pk_root = sk
    opt_rand = opt_rand if opt_rand is not None else pk_seed
    r = _shake(sk_prf + opt_rand + msg).digest(p.n)
    digest = _shake(r + pk_seed + pk_root + msg).digest(p.m)
    md, idx_tree, idx_leaf = _digest_split(p, digest)
    adrs = Adrs()
    adrs.set_tree(idx_tree)
    adrs.set_type_clear(FORS_TREE)
    adrs.set_kp(idx_leaf)
    sig_fors = fors_sign(p, md, sk_seed, pk_seed, adrs)
    pk_fors = fors_pk_from_sig(p, sig_fors, md, pk_seed, adrs)
    sig_ht = ht_sign(p, pk_fors, sk_seed, pk_seed, idx_tree, idx_leaf)
    return r, sig_fors, sig_ht


def verify(p, msg, sig, pk):
    pk_seed, pk_root = pk
    r, sig_fors, sig_ht = sig
    digest = _shake(r + pk_seed + pk_root + msg).digest(p.m)
    md, idx_tree, idx_leaf = _digest_split(p, digest)
    adrs = Adrs()
    adrs.set_tree(idx_tree)
    adrs.set_type_clear(FORS_TREE)
    adrs.set_kp(idx_leaf)
    pk_fors = fors_pk_from_sig(p, sig_fors, md, pk_seed, adrs)
    return ht_verify(p, pk_fors, sig_ht, pk_seed, idx_tree, idx_leaf, pk_root)


def serializa(p, sig):
    r, sig_fors, sig_ht = sig
    out = bytearray(r)
    for sk, auth in sig_fors:
        out += sk
        for a in auth:
            out += a
    for wsig, auth in sig_ht:
        for x in wsig:
            out += x
        for a in auth:
            out += a
    return bytes(out)


def desserializa(p, b):
    n = p.n
    pos = 0
    def take(k):
        nonlocal pos
        v = b[pos:pos + k]
        pos += k
        return v
    r = take(n)
    fors = []
    for _ in range(p.k):
        sk = take(n)
        fors.append((sk, [take(n) for _ in range(p.a)]))
    ht = []
    for _ in range(p.d):
        w = [take(n) for _ in range(p.len)]
        ht.append((w, [take(n) for _ in range(p.hp)]))
    assert pos == len(b), (pos, len(b))
    return r, fors, ht
