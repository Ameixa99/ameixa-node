// Loads the built bundle exactly as a page would and produces v2 transactions for Python to check.
const fs = require('fs'), vm = require('vm');
const ctxVm = { crypto: globalThis.crypto, btoa, TextEncoder, Uint8Array, DataView, BigInt, console };
ctxVm.globalThis = ctxVm;
vm.createContext(ctxVm);
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), ctxVm);
const P = ctxVm.AmeixaPQ;
const v = JSON.parse(fs.readFileSync(process.argv[3]));
const REDE = 'ameixa-mainnet', GEN = '0a25a3ba4f9c6d7d5c73ebd74df7c962658032b09aa0a75210be7dc4c04796ce';
const out = { enderecos: [], txs: [] };
for (const c of v.carteiras) {
  const k = P.chaves(c.seed);
  out.enderecos.push({ seed: c.seed, esperado: c.address, obtido: k.address, valido: P.enderecoV2Valido(k.address) });
}
const k0 = P.chaves(v.carteiras[0].seed), k1 = P.chaves(v.carteiras[1].seed);
const t = { type: 'transfer2', src: k0.address, dst: k1.address, amount: 123456, nonce: 0 };
out.txs.push({ registrado: false, tx: P.montar(k0, t, REDE, GEN, false), txid: P.txid(t) });
out.txs.push({ registrado: true, tx: P.montar(k0, { ...t, nonce: 1 }, REDE, GEN, true) });
out.txs.push({ resgate: true, tx: P.montarResgate(k0, { ...t, nonce: 2 }, REDE, GEN) });
const m = { type: 'mint2', dst: k1.address, amount: 1, numbers: [3], seed: 'ab'.repeat(32), nonce: '77', host: k0.address, ref: 'cd'.repeat(32) };
out.txs.push({ registrado: false, tx: P.montar(k1, m, REDE, GEN, false), txid: P.txid(m) });
out.invalido = [P.enderecoV2Valido(k0.address.toLowerCase()), P.enderecoV2Valido(k0.address.slice(0, -1) + 'Q')];
fs.writeFileSync('saida_pacote.json', JSON.stringify(out));
