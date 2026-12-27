"""Account state: balances, nonces and per-phase mining state."""

import json
import os
import re
import hashlib
import threading

from ledger.safe_jsonl import recuperar_cauda_truncada
from ledger import producers as produtores, rules_v2 as regras_v2, snapshot as retrato
from ledger import chain_file as arquivo_cadeia

from ecdsa import VerifyingKey, SECP256k1, BadSignatureError

from ledger.crypto_lock import CRYPTO_LOCK
from ledger.tx_index import IndiceTx
from ledger.phases import (
    MAX_SUPPLY,
    MICRO_PER_COIN,
    get_phase_for_mined,
)

STATE_FILE = os.path.join(os.path.dirname(__file__), "state.json")
BLOCKS_FILE = os.path.join(os.path.dirname(__file__), "blocks.jsonl")

_OLD_BLOCKS_FILE = os.path.join(os.path.dirname(__file__), "blocks.json")


def _migrar_formato_antigo_se_precisar():
    if os.path.exists(BLOCKS_FILE):
        return
    if not os.path.exists(_OLD_BLOCKS_FILE):
        return
    with open(_OLD_BLOCKS_FILE) as f:
        blocos_antigos = json.load(f)
    with open(BLOCKS_FILE, "w") as f:
        for b in blocos_antigos:
            f.write(json.dumps(b) + "\n")


def pubkey_to_address(pub_hex: str) -> str:
    """Address = 'AMEIXA' + first 40 hex digits of SHA-256(public key)."""
    if not isinstance(pub_hex, str):
        raise RuntimeError(f"pub must be a hex string, got {type(pub_hex).__name__}")
    with CRYPTO_LOCK:
        try:
            pub_bytes = bytes.fromhex(pub_hex)
        except ValueError:
            raise RuntimeError("pub is not valid hex")
        h = hashlib.sha256(pub_bytes).hexdigest()
        return "AMEIXA" + h[:40]


ADDRESS_PREFIX = "AMEIXA"
ADDRESS_LENGTH = 46


_RE_ENDERECO = re.compile(r"AMEIXA[0-9a-f]{40}")


def is_valid_address_format(addr) -> bool:
    """Canonical address: 'AMEIXA' followed by 40 lowercase hex digits."""
    return isinstance(addr, str) and _RE_ENDERECO.fullmatch(addr) is not None


def is_valid_address_format_legado(addr) -> bool:
    """Address format accepted before the strict rules activate."""
    if not isinstance(addr, str):
        return False
    if len(addr) != ADDRESS_LENGTH:
        return False
    if not addr.startswith(ADDRESS_PREFIX):
        return False
    resto = addr[len(ADDRESS_PREFIX):]
    try:
        if len(bytes.fromhex(resto)) != 20:
            return False
    except ValueError:
        return False
    return True


def _require_hex(value, field_name):
    if not isinstance(value, str):
        raise RuntimeError(f"{field_name} must be a hex string, got {type(value).__name__}")
    try:
        return bytes.fromhex(value)
    except ValueError:
        raise RuntimeError(f"{field_name} is not valid hex")


class Ledger:
    """Account state read incrementally from the chain file."""
    def __init__(self):
        self.lock = threading.RLock()

        self.balances = {}
        self.nonces = {}
        self.total_emitted = 0
        self.total_mined = 0

        self.last_mint_ts = {}

        self.fee_pool_micro = 0
        self.recycled_available = 0

        self.prod_last = {}
        self.chaves_v2 = {}

        self.indice = IndiceTx(BLOCKS_FILE + ".idx.sqlite")

        self._last_synced_height = -1
        self._last_synced_hash = None

        self._last_synced_byte_offset = None
        self._last_synced_line_start = None

        self._last_synced_mtime = None

        self._rebuild_from_chain()


    def _rebuild_from_chain(self):
        with self.lock:
            self._rebuild_from_chain_unlocked()

    def _snapshot_estado(self):
        return (
            dict(self.balances), dict(self.nonces), self.total_emitted,
            self.total_mined, dict(self.last_mint_ts), self.fee_pool_micro,
            self.recycled_available, self._last_synced_height,
            self._last_synced_hash, self._last_synced_byte_offset,
            self._last_synced_line_start, self._last_synced_mtime,
            dict(self.prod_last), dict(self.chaves_v2),
        )

    def _restaurar_estado(self, snapshot):
        (self.balances, self.nonces, self.total_emitted, self.total_mined,
         self.last_mint_ts, self.fee_pool_micro, self.recycled_available,
         self._last_synced_height, self._last_synced_hash,
         self._last_synced_byte_offset, self._last_synced_line_start,
         self._last_synced_mtime, self.prod_last, self.chaves_v2) = snapshot

    def _prefixo_ainda_bate(self, tamanho_atual):
        if self._last_synced_line_start is None:
            return False
        if tamanho_atual < self._last_synced_byte_offset:
            return False

        with arquivo_cadeia.abrir(BLOCKS_FILE, "r") as f:
            f.seek(self._last_synced_line_start)
            ultima_linha = f.readline()

        if not ultima_linha:
            return False

        try:
            bloco = json.loads(ultima_linha.strip())
        except json.JSONDecodeError:
            return False

        return bloco.get("hash") == self._last_synced_hash

    def _rebuild_from_chain_unlocked(self):
        _migrar_formato_antigo_se_precisar()

        if not os.path.exists(BLOCKS_FILE):
            raise RuntimeError("blocks.json missing")

        tamanho_atual = arquivo_cadeia.tamanho(BLOCKS_FILE)
        mtime_atual = arquivo_cadeia.data_de_modificacao(BLOCKS_FILE)

        if (self._last_synced_byte_offset is not None
                and tamanho_atual == self._last_synced_byte_offset
                and mtime_atual == self._last_synced_mtime):
            return

        if (self._last_synced_byte_offset is not None
                and self._prefixo_ainda_bate(tamanho_atual)):

            novos_blocos = []
            cauda_incompleta = False
            posicao_inicio_ultima_linha_nova = self._last_synced_byte_offset
            with arquivo_cadeia.abrir(BLOCKS_FILE, "r") as f:
                f.seek(self._last_synced_byte_offset)
                pos = self._last_synced_byte_offset
                for linha in f:
                    linha_limpa = linha.strip()
                    if linha_limpa:
                        try:
                            novos_blocos.append((pos, json.loads(linha_limpa)))
                        except json.JSONDecodeError:
                            if not linha.endswith("\n"):
                                cauda_incompleta = True
                                break
                            raise
                    pos += len(linha)

            snapshot = self._snapshot_estado()
            try:
                self._apply_new_blocks([b for _, b in novos_blocos])
                if novos_blocos:
                    self.indice.acrescentar([b for _, b in novos_blocos])
            except Exception:
                self._restaurar_estado(snapshot)
                raise

            if novos_blocos:
                self._last_synced_line_start = novos_blocos[-1][0]
                self._last_synced_hash = novos_blocos[-1][1]["hash"]
            self._last_synced_byte_offset = pos if cauda_incompleta else tamanho_atual
            self._last_synced_mtime = mtime_atual

            self._persist()
            return

        self.balances = {}
        self.nonces = {}
        self.total_emitted = 0
        self.total_mined = 0
        self.last_mint_ts = {}
        self.fee_pool_micro = 0
        self.recycled_available = 0
        self.prod_last = {}
        self.chaves_v2 = {}
        self._last_synced_height = -1
        self._last_synced_hash = None
        self._last_synced_line_start = None

        cauda_incompleta = False
        if recuperar_cauda_truncada(BLOCKS_FILE):
            tamanho_atual = arquivo_cadeia.tamanho(BLOCKS_FILE)
            mtime_atual = arquivo_cadeia.data_de_modificacao(BLOCKS_FILE)

        meta_h, meta_hash = self.indice.meta()
        if meta_h < 0:
            self.indice.zerar()
        refazer_indice = False
        snapshot = self._snapshot_estado()
        ultima_pos = None
        n_blocos = 0
        try:
            for lote in self._ler_em_lotes():
                if lote == "CAUDA_INCOMPLETA":
                    cauda_incompleta = True
                    break
                blocos = [b for _, b in lote]
                self._apply_new_blocks(blocos)
                if not refazer_indice:
                    for blk in blocos:
                        if blk["height"] == meta_h and blk["hash"] != meta_hash:
                            refazer_indice = True
                            break
                if not refazer_indice:
                    novos = [blk for blk in blocos if blk["height"] > meta_h]
                    if novos:
                        self.indice.acrescentar(novos)
                ultima_pos = lote[-1][0]
                n_blocos += len(lote)
            if n_blocos - 1 < meta_h:
                refazer_indice = True
            if refazer_indice:
                self.indice.zerar()
                for lote in self._ler_em_lotes():
                    if lote == "CAUDA_INCOMPLETA":
                        break
                    self.indice.acrescentar([b for _, b in lote])
        except Exception:
            self._restaurar_estado(snapshot)
            raise

        self._last_synced_line_start = ultima_pos
        self._last_synced_byte_offset = self._fim_da_ultima_linha if cauda_incompleta else tamanho_atual
        self._last_synced_mtime = mtime_atual

        self._persist()

    _fim_da_ultima_linha = 0

    def _ler_em_lotes(self, tamanho=2000):
        lote = []
        pos = 0
        with arquivo_cadeia.abrir(BLOCKS_FILE, "r") as f:
            for linha in f:
                linha_limpa = linha.strip()
                if linha_limpa:
                    try:
                        lote.append((pos, json.loads(linha_limpa)))
                    except json.JSONDecodeError:
                        if not linha.endswith("\n"):
                            self._fim_da_ultima_linha = pos
                            if lote:
                                yield lote
                            yield "CAUDA_INCOMPLETA"
                            return
                        raise
                    if len(lote) >= tamanho:
                        yield lote
                        lote = []
                pos += len(linha)
        self._fim_da_ultima_linha = pos
        if lote:
            yield lote

    def _checar_sequencia(self, blk):
        """The block file must be one linear chain: each line is the child of the previous one."""
        altura = blk.get("height")
        if isinstance(altura, bool) or not isinstance(altura, int):
            raise RuntimeError("blocks file: block height is not an integer")
        esperada = self._last_synced_height + 1
        if altura != esperada:
            raise RuntimeError(
                f"blocks file out of sequence: found height {altura}, expected {esperada} "
                f"(repeated, missing or reordered block)")
        if altura > 0 and blk.get("prev_hash") != self._last_synced_hash:
            raise RuntimeError(
                f"blocks file out of sequence: block {altura} does not follow the previous block")

    def _carregar_base_se_for(self, blk):
        r = retrato.ler_base()
        if r is None or r.get("height") != blk["height"]:
            return
        if r.get("hash") != blk["hash"]:
            raise RuntimeError("base snapshot does not belong to this chain")
        self.balances, self.nonces, self.last_mint_ts, self.prod_last, self.chaves_v2 = {}, {}, {}, {}, {}
        for addr, saldo, nonce, vitoria, produziu, chaves in r["accounts"]:
            if saldo:
                self.balances[addr] = saldo
            if nonce:
                self.nonces[addr] = nonce
            if vitoria is not None:
                self.last_mint_ts[addr] = vitoria
            if chaves is not None:
                self.chaves_v2[addr] = tuple(bytes.fromhex(x) for x in chaves)
            if produziu is not None:
                self.prod_last[addr] = produziu
        g = r["global"]
        self.total_emitted, self.total_mined = g["total_emitted"], g["total_mined"]
        self.fee_pool_micro, self.recycled_available = g["fee_pool_micro"], g["recycled_available"]

    def _apply_new_blocks(self, blocks):
        for blk in blocks:

            self._checar_sequencia(blk)

            height = blk["height"]
            ts = blk.get("timestamp", 0)
            if blk.get("pruned") is True:
                self._carregar_base_se_for(blk)
                self._last_synced_height = height
                self._last_synced_hash = blk["hash"]
                continue
            self._fase_do_bloco = get_phase_for_mined(self.total_mined)

            for tx in blk.get("txs", []):

                t = tx["type"]
                registro_novo = None
                if regras_v2.eh_v2(tx):
                    if not produtores.v22(height):
                        raise RuntimeError("v22 transactions are not allowed before the activation height")
                    if not regras_v2.canonica(tx):
                        raise RuntimeError("transaction fields are not canonical")
                    registro_novo = regras_v2.autorizar(tx, self.chaves_v2.get(regras_v2.dono(tx)), height)
                elif produtores.v22(height):
                    regras_v2.checar_destino(tx, height)


                if t == "genesis":

                    if height != 0:
                        raise RuntimeError("GENESIS only allowed in block 0")

                    self._credit_mint_whole(tx["dst"], tx["amount"])


                elif t in ("mint", "mint2"):

                    for r in (("dst", "amount", "seed", "nonce") if t == "mint2"
                              else ("dst", "amount", "seed", "nonce", "pub", "sig", "msg")):
                        if r not in tx:
                            raise RuntimeError("invalid mint format")

                    host = tx.get("host")
                    if host is not None and not isinstance(host, str):
                        raise RuntimeError("host must be a string")
                    host_no_msg = host if host else ""
                    if produtores.tem_campos_de_recibo(tx) and (
                            not host or not produtores.exige_recibo_host(height)):
                        raise RuntimeError("host receipt not allowed")

                    recycled_flag = tx.get("recycled", False)
                    if not isinstance(recycled_flag, bool):
                        raise RuntimeError("recycled must be a boolean")

                    if not isinstance(tx["nonce"], str):
                        raise RuntimeError("mint nonce must be a string")

                    if t == "mint":
                        with CRYPTO_LOCK:
                            if pubkey_to_address(tx["pub"]) != tx["dst"]:
                                raise RuntimeError("mint pubkey does not match dst")

                            vk = VerifyingKey.from_string(
                                _require_hex(tx["pub"], "mint pub"),
                                curve=SECP256k1,
                                hashfunc=hashlib.sha256,
                            )
                            expected_msg = (
                                f"mint:{tx['dst']}:{tx['seed']}:{tx['nonce']}:{host_no_msg}:"
                                f"{1 if recycled_flag else 0}"
                                + (f":ref:{tx['ref']}" if tx.get("ref") is not None else "")
                            ).encode()
                            msg_recebida = _require_hex(tx["msg"], "mint msg")

                            if msg_recebida != expected_msg:
                                expected_msg_antigo = f"mint:{tx['dst']}:{tx['seed']}:{tx['nonce']}".encode()
                                formato_antigo_valido = (
                                    msg_recebida == expected_msg_antigo
                                    and not host
                                    and not recycled_flag
                                    and tx.get("ref") is None
                                )
                                if not formato_antigo_valido:
                                    raise RuntimeError("mint msg does not match tx content")
                                expected_msg = expected_msg_antigo
                            try:
                                vk.verify(_require_hex(tx["sig"], "mint sig"), expected_msg)
                            except BadSignatureError:
                                raise RuntimeError("invalid mint signature")

                    amount = tx["amount"]

                    if produtores.reciclagem_imediata(height):
                        recycled_flag = self.recycled_available >= amount

                    if recycled_flag:
                        if self.recycled_available < amount:
                            raise RuntimeError("no recycled coin available")
                        self.recycled_available -= amount
                        self._credit_mint_reward(tx["dst"], amount, host, bump_total_emitted=False, height=height, ts=ts, tx=tx)
                    else:
                        self._credit_mint_reward(tx["dst"], amount, host, bump_total_emitted=True, height=height, ts=ts, tx=tx)

                    self.total_mined += amount
                    self.last_mint_ts[tx["dst"]] = ts


                elif t in ("transfer", "transfer2"):

                    src = tx["src"]
                    dst = tx["dst"]
                    amount_micro = tx["amount"]
                    nonce = tx.get("nonce")
                    sig_hex = tx.get("sig")
                    pub_hex = tx.get("pub")
                    msg_hex = tx.get("msg")

                    if nonce is None or (t == "transfer" and None in (sig_hex, pub_hex, msg_hex)):
                        raise RuntimeError("transfer missing fields")

                    if not isinstance(src, str) or not isinstance(dst, str):
                        raise RuntimeError("src/dst must be strings")

                    if not isinstance(nonce, int) or isinstance(nonce, bool) or nonce < 0:
                        raise RuntimeError("invalid nonce type")

                    if t == "transfer":
                        with CRYPTO_LOCK:
                            derived = pubkey_to_address(pub_hex)

                            if derived != src:
                                raise RuntimeError(
                                    f"pubkey does not match src: {derived} != {src}"
                                )

                            vk = VerifyingKey.from_string(
                                _require_hex(pub_hex, "transfer pub"),
                                curve=SECP256k1,
                                hashfunc=hashlib.sha256,
                            )

                            msg = _require_hex(msg_hex, "transfer msg")
                            sig = _require_hex(sig_hex, "transfer sig")

                            if msg != f"{src}->{dst}:{amount_micro}:{nonce}".encode():
                                raise RuntimeError("signed message does not match transaction fields")

                            try:
                                vk.verify(sig, msg)
                            except BadSignatureError:
                                raise RuntimeError("invalid signature")

                    expected = self.nonces.get(src, 0)

                    if nonce != expected:
                        raise RuntimeError(
                            f"invalid nonce for {src}: got {nonce}, expected {expected}"
                        )

                    if not isinstance(amount_micro, int) or isinstance(amount_micro, bool) or amount_micro <= 0:
                        raise RuntimeError("invalid amount")

                    tip_micro = regras_v2.gorjeta(tx)
                    if "tip" in tx and (t != "transfer2" or not produtores.gorjeta(height)):
                        raise RuntimeError("tip not allowed here")
                    if self.balances.get(src, 0) < amount_micro + tip_micro:
                        raise RuntimeError("insufficient funds")

                    fee_bps = (self._fase_do_bloco if produtores.regras_v2(height)
                               else get_phase_for_mined(self.total_mined))["fee_bps"]
                    fee_micro = (amount_micro * fee_bps) // 10_000
                    piso_micro = produtores.taxa_minima_micro(height)
                    if piso_micro:
                        fee_micro = max(fee_micro, piso_micro)
                        if amount_micro <= fee_micro:
                            raise RuntimeError("amount must be greater than the transfer fee")
                    net_micro = amount_micro - fee_micro

                    self.balances[src] -= amount_micro + tip_micro
                    self.balances[dst] = self.balances.get(dst, 0) + net_micro

                    self.fee_pool_micro += fee_micro + tip_micro
                    while self.fee_pool_micro >= MICRO_PER_COIN:
                        self.fee_pool_micro -= MICRO_PER_COIN
                        self.recycled_available += 1

                    self.nonces[src] = expected + 1

                else:
                    raise RuntimeError(f"unknown tx type: {t}")
                if registro_novo is not None:
                    self.chaves_v2[regras_v2.dono(tx)] = registro_novo

            produtores.registrar_bloco(self.prod_last, height, ts, blk.get("producer"), blk.get("txs", []))

            self._last_synced_height = height
            self._last_synced_hash = blk["hash"]


    def _credit_mint_whole(self, addr, amount_whole):
        """Credit whole coins."""
        if self.total_emitted + amount_whole > MAX_SUPPLY:
            raise RuntimeError("MAX SUPPLY exceeded")

        self.balances[addr] = self.balances.get(addr, 0) + amount_whole * MICRO_PER_COIN
        self.total_emitted += amount_whole


    def _credit_mint_reward(self, addr, amount_whole, host, bump_total_emitted, height=0, ts=0, tx=None):
        """Credit a mint reward, splitting it with an eligible host."""
        if bump_total_emitted:
            if self.total_emitted + amount_whole > MAX_SUPPLY:
                raise RuntimeError("MAX SUPPLY exceeded")
            self.total_emitted += amount_whole

        amount_micro = amount_whole * MICRO_PER_COIN

        if host:
            valida = (regras_v2.endereco_valido if produtores.v22(height)
                      else is_valid_address_format if produtores.regras_estritas(height)
                      else is_valid_address_format_legado)
            if not valida(host):
                raise RuntimeError("host must be a valid Ameixa address")
            bonus_bps = (self._fase_do_bloco if produtores.regras_v2(height)
                         else get_phase_for_mined(self.total_mined))["host_bonus_bps"]
            if (not produtores.host_recebe_bonus(self.prod_last, host, height, ts)
                    or (tx is not None and not produtores.hospedagem_conta(tx, height))):
                bonus_bps = 0
            bonus_micro = (amount_micro * bonus_bps) // 10_000
            if bonus_micro:
                self.balances[host] = self.balances.get(host, 0) + bonus_micro
            self.balances[addr] = self.balances.get(addr, 0) + (amount_micro - bonus_micro)
        else:
            self.balances[addr] = self.balances.get(addr, 0) + amount_micro


    def _persist(self):
        data = {
            "balances": self.balances,
            "nonces": self.nonces,
            "total_emitted": self.total_emitted,
            "phase": self.get_phase(),
            "last_mint_ts": self.last_mint_ts,
            "fee_pool_micro": self.fee_pool_micro,
            "recycled_available": self.recycled_available,
        }

        with open(STATE_FILE, "w") as f:
            json.dump(data, f, indent=2)


    def get_balance_micro(self, addr):
        """Exact balance in micro-units."""
        with self.lock:
            return self.balances.get(addr, 0)

    def get_balance(self, addr):
        """Balance in coins (float), for display only."""
        return self.get_balance_micro(addr) / MICRO_PER_COIN

    def get_balance_display(self, addr):
        value = self.get_balance(addr)
        s = f"{value:.6f}".rstrip("0").rstrip(".")
        return s if s else "0"

    def get_nonce(self, addr):
        with self.lock:
            return self.nonces.get(addr, 0)

    def get_address_history(self, addr):
        total, pagina = self.indice.pagina(addr, 1 << 30, 0)
        return pagina[::-1]

    def get_address_history_page(self, addr, limit, offset):
        with self.lock:
            return self.indice.pagina(addr, limit, offset)

    def get_tx_height(self, txid):
        with self.lock:
            return self.indice.altura_da_tx(txid)

    def get_total_emitted(self):
        with self.lock:
            return self.total_emitted

    def get_last_mint_ts(self, addr):
        with self.lock:
            return self.last_mint_ts.get(addr, 0)

    def get_recycled_available(self):
        with self.lock:
            return self.recycled_available


    def get_phase(self):
        with self.lock:
            return get_phase_for_mined(self.total_mined)["phase"]

    def get_phase_dict(self):
        with self.lock:
            return dict(get_phase_for_mined(self.total_mined))

    def get_total_mined(self):
        with self.lock:
            return self.total_mined
