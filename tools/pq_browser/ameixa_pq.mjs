// Ameixa v2 wallet in the browser: the same derivation, addresses and signatures as ledger/pq.py
// and ledger/rules_v2.py. Built into one file (ameixa-pq.min.js) that exposes window.AmeixaPQ.
import { ml_dsa65 } from '@noble/post-quantum/ml-dsa.js';
import { slh_dsa_shake_128s } from '@noble/post-quantum/slh-dsa.js';
import { secp256k1 } from '@noble/curves/secp256k1.js';
import { sha256 } from '@noble/hashes/sha2.js';
import { shake256 } from '@noble/hashes/sha3.js';
import { bech32m } from '@scure/base';

const enc = (s) => new TextEncoder().encode(s);
const cat = (...a) => {
  const r = new Uint8Array(a.reduce((n, x) => n + x.length, 0));
  let o = 0;
  for (const x of a) { r.set(x, o); o += x.length; }
  return r;
};
const hex = (b) => Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');
const unhex = (h) => {
  if (typeof h !== 'string' || h.length % 2 || /[^0-9a-f]/.test(h)) throw new Error('bad hex');
  const r = new Uint8Array(h.length / 2);
  for (let i = 0; i < r.length; i++) r[i] = parseInt(h.substr(2 * i, 2), 16);
  return r;
};
const b64 = (b) => {
  let s = '';
  for (const x of b) s += String.fromCharCode(x);
  return btoa(s);
};
const N = secp256k1.Point.CURVE().n;

function u32(n) {
  const c = new Uint8Array(4);
  new DataView(c.buffer).setUint32(0, n);
  return c;
}

// Same canonical JSON as Python json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=True)
// for the values a v2 transaction can hold (ASCII strings, integers, lists, booleans).
function jsonCanonico(v) {
  if (Array.isArray(v)) return '[' + v.map(jsonCanonico).join(',') + ']';
  if (v !== null && typeof v === 'object') {
    return '{' + Object.keys(v).sort().map((k) => JSON.stringify(k) + ':' + jsonCanonico(v[k])).join(',') + '}';
  }
  if (typeof v === 'number' && !Number.isSafeInteger(v)) throw new Error('only safe integers');
  if (typeof v === 'string' && /[^\x20-\x7e]/.test(v)) throw new Error('only printable ASCII');
  return JSON.stringify(v);
}

const NUCLEO = {
  transfer2: ['type', 'src', 'dst', 'amount', 'nonce', 'tip'],
  mint2: ['type', 'dst', 'amount', 'numbers', 'seed', 'nonce', 'host', 'recycled', 'ref',
          'template_height', 'template_producer', 'commons_root'],
};

function nucleo(tx) {
  const campos = NUCLEO[tx.type];
  if (!campos) throw new Error('not a v2 transaction');
  const c = {};
  for (const k of campos) if (k in tx) c[k] = tx[k];
  return enc(jsonCanonico(c));
}

function contexto(rede, genese, tipo) {
  const ctx = enc(`AMEIXA|${rede}|${genese}|${tipo}`);
  if (ctx.length > 255) throw new Error('context too long');
  return ctx;
}

const mensagemEcdsa = (ctx, msg) => cat(new Uint8Array([0, ctx.length]), ctx, msg);

function chaves(seedHex) {
  const seed = unhex(seedHex);
  if (seed.length !== 32) throw new Error('the v2 seed has 32 bytes');
  let d;
  for (let ctr = 0; ; ctr++) {
    d = BigInt('0x' + hex(sha256(cat(enc('AMEIXA-ECDSA'), seed, u32(ctr)))));
    if (d >= 1n && d < N) break;
  }
  const ecSk = unhex(d.toString(16).padStart(64, '0'));
  const ecPub = secp256k1.getPublicKey(ecSk, false).slice(1);
  const ml = ml_dsa65.keygen(sha256(cat(enc('AMEIXA-MLDSA'), seed)));
  const slh = slh_dsa_shake_128s.keygen(shake256(cat(enc('AMEIXA-SLHDSA'), seed), { dkLen: 48 }));
  const hd = sha256(cat(enc('AMEIXA-DAILY'), ecPub, ml.publicKey));
  const hr = sha256(cat(enc('AMEIXA-RESCUE'), slh.publicKey));
  const commit = sha256(cat(enc('AMEIXA-ADDR-v2'), hd, hr));
  const address = bech32m.encode('ameixa', [1, ...bech32m.toWords(commit)]).toUpperCase();
  return {
    address,
    assinarDiaADia(ctx, msg) {
      return { ec: secp256k1.sign(mensagemEcdsa(ctx, msg), ecSk), ml: ml_dsa65.sign(msg, ml.secretKey, { context: ctx }) };
    },
    assinarResgate(ctx, msg) {
      return slh_dsa_shake_128s.sign(msg, slh.secretKey, { context: ctx });
    },
    ecPub, mlPub: ml.publicKey, slhPub: slh.publicKey, hd, hr,
  };
}

function novaSeed() {
  const s = new Uint8Array(32);
  crypto.getRandomValues(s);
  return hex(s);
}

function enderecoV2Valido(addr) {
  if (typeof addr !== 'string' || addr !== addr.toUpperCase() || addr.length !== 66) return false;
  try {
    const d = bech32m.decode(addr.toLowerCase(), 90);
    return d.prefix === 'ameixa' && d.words[0] === 1 && bech32m.fromWords(d.words.slice(1)).length === 32;
  } catch (e) {
    return false;
  }
}

// Signs the content fields (daily path); adds the public keys while the address is not registered.
function montar(k, conteudo, rede, genese, registrado) {
  const tx = { ...conteudo };
  const ctx = contexto(rede, genese, tx.type);
  const s = k.assinarDiaADia(ctx, nucleo(tx));
  tx.ec_sig = b64(s.ec);
  tx.ml_sig = b64(s.ml);
  if (!registrado) {
    tx.ec_pub = b64(k.ecPub);
    tx.ml_pub = b64(k.mlPub);
    tx.h_rescue = hex(k.hr);
  }
  return tx;
}

function montarResgate(k, conteudo, rede, genese) {
  const tx = { ...conteudo };
  tx.slh_sig = b64(k.assinarResgate(contexto(rede, genese, tx.type), nucleo(tx)));
  tx.slh_pub = b64(k.slhPub);
  tx.h_daily = hex(k.hd);
  return tx;
}

const txid = (tx) => hex(sha256(nucleo(tx)));

// Keys of addresses created before v2 (AMEIXA + 40 hex): secp256k1, signature r||s over the SHA-256 of
// the message, with low s (the form the network accepts).
function legado(seedHex) {
  if (typeof seedHex !== 'string' || !/^[0-9a-fA-F]{64}$/.test(seedHex)) throw new Error('bad key');
  const d = BigInt('0x' + seedHex);
  if (d <= 0n || d >= N) throw new Error('bad key');
  const sk = unhex(seedHex.toLowerCase());
  return Object.freeze({
    pubHex: hex(secp256k1.getPublicKey(sk, false)),
    assinar: (hash32) => secp256k1.sign(hash32, sk, { prehash: false, lowS: true }),
  });
}

function novaChaveLegada() {
  for (;;) {
    const s = novaSeed();
    try { legado(s); return s; } catch (e) { /* outside the curve order: draw again */ }
  }
}

globalThis.AmeixaPQ = Object.freeze({ chaves, novaSeed, enderecoV2Valido, montar, montarResgate, nucleo, txid, jsonCanonico, legado, novaChaveLegada });
