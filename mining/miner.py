"""Command-line miner."""

import hashlib
import json
import time
import os
import secrets

from wallet.wallet import Wallet
from ledger.mempool import Mempool
from ledger.ledger import Ledger
from ledger.phases import (
    get_phase_for_mined,
    effective_pow_bits,
    sorteio_do_seed,
    MAX_SUPPLY,
)
from ledger.pow_hash import memory_hard_hexdigest

BLOCKS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ledger", "blocks.jsonl")


def _ler_ultima_linha(caminho, tamanho_bloco=4096):
    with open(caminho, "rb") as f:
        f.seek(0, os.SEEK_END)
        tamanho_arquivo = f.tell()
        pedaco = b""
        posicao = tamanho_arquivo
        while posicao > 0:
            ler = min(tamanho_bloco, posicao)
            posicao -= ler
            f.seek(posicao)
            pedaco = f.read(ler) + pedaco
            linhas = pedaco.splitlines()
            if len(linhas) > 1 or posicao == 0:
                for linha in reversed(linhas):
                    if linha.strip():
                        return linha.decode()
    return None

PROGRESS_INTERVAL_SECONDS = 2


class Miner:
    def __init__(self, ledger: Ledger, mempool: Mempool, chain=None, admissao=None):
        self.ledger = ledger
        self.mempool = mempool
        self.admissao = admissao
        self.chain = chain


    def _current_phase(self):
        return get_phase_for_mined(self.ledger.get_total_mined())


    def mine(self, wallet: Wallet, number: int, max_attempts: int = None,
             progress_callback=None, host: str = None):

        phase = self._current_phase()

        if not (1 <= number <= phase["range"]):
            return {"status": "out_of_range", "range": phase["range"]}

        use_recycled = False
        if self.ledger.get_total_emitted() >= MAX_SUPPLY:
            if self.ledger.get_recycled_available() <= 0:
                return {"status": "supply_exhausted"}
            use_recycled = True

        last_ts = self.ledger.get_last_mint_ts(wallet.address)
        now = int(time.time())
        remaining = phase["cooldown_seconds"] - (now - last_ts)
        if remaining > 0:
            return {"status": "cooldown", "seconds_remaining": remaining}

        for wrapper in self.mempool.all().values():
            pending = wrapper["tx"]
            if pending.get("type") == "mint" and pending.get("dst") == wallet.address:
                return {"status": "pending_block", "message": "waiting for the block to confirm"}

        try:
            if self.chain is not None:
                prev_hash = self.chain.tip()["hash"]
            else:
                linha = _ler_ultima_linha(BLOCKS_FILE)
                prev_hash = json.loads(linha)["hash"]
        except Exception as e:
            return {"status": "error", "detail": str(e)}

        if self.chain is not None:
            phase, bits = self.chain.get_mining_target()
            if not (1 <= number <= phase["range"]):
                return {"status": "out_of_range", "range": phase["range"]}
        else:
            bits = effective_pow_bits(phase, recent_win_gaps=[])
        target = 1 << (256 - bits)

        if max_attempts is None:
            max_attempts = (1 << bits) * 200

        numbers = [number]
        numbers_json = json.dumps(numbers, sort_keys=True)

        attempts = 0
        nonce = secrets.randbelow(2**32)
        start_time = time.time()
        last_progress = start_time
        last_tip_check = start_time
        usar_ref = False
        if self.chain is not None:
            try:
                usar_ref = bool(self.chain.janela_de_referencia()[0])
            except Exception:
                usar_ref = False

        while attempts < max_attempts:

            data = (
                prev_hash
                + wallet.address
                + numbers_json
                + str(nonce)
            )

            try:
                seed = memory_hard_hexdigest(data.encode())
                seed_int = int(seed, 16)
            except Exception:
                nonce += 1
                attempts += 1
                continue

            if seed_int < target:
                draw = sorteio_do_seed(seed, phase)

                if draw != number:
                    return {
                        "status": "lose",
                        "number": draw,
                        "attempts": attempts + 1,
                    }

                return self._submit_win(wallet, numbers, seed, nonce, phase, use_recycled, host, attempts + 1,
                                        ref=prev_hash if usar_ref else None)

            nonce += 1
            attempts += 1

            if attempts % 200_000 == 0:
                time.sleep(0.001)

            now = time.time()

            if self.chain is not None and now - last_tip_check >= 1.0:
                last_tip_check = now
                try:
                    tip_now = self.chain.tip()["hash"]
                    if tip_now != prev_hash:
                        janela, recentes = self.chain.janela_de_referencia()
                        if not (janela and prev_hash in recentes):
                            prev_hash = tip_now
                        _t, phase, bits, use_recycled = self.chain.parametros_de_mineracao()
                        if not (1 <= number <= phase["range"]):
                            return {"status": "out_of_range", "range": phase["range"]}
                        target = 1 << (256 - bits)
                        usar_ref = bool(janela)
                except Exception:
                    pass

            if progress_callback and now - last_progress >= PROGRESS_INTERVAL_SECONDS:
                progress_callback(attempts, now - start_time)
                last_progress = now

        return {"status": "timeout", "attempts": attempts}


    def _submit_win(self, wallet, numbers, seed, nonce, phase, recycled=False, host: str = None, attempts: int = None,
                    ref: str = None):

        pool = self.mempool.all()

        for wrapper in pool.values():
            tx = wrapper["tx"]
            if tx.get("type") == "mint" and tx.get("dst") == wallet.address:
                return {
                    "status": "pending_block",
                    "message": "waiting for the block to confirm",
                    "attempts": attempts,
                }

        from ledger.chain import MINT_REWARD

        host_no_msg = host if host else ""
        msg = (f"mint:{wallet.address}:{seed}:{nonce}:{host_no_msg}:{1 if recycled else 0}"
               + (f":ref:{ref}" if ref else "")).encode()
        sig = wallet.sign(msg).hex()
        pub = wallet.pub_hex()

        tx = {
            "type": "mint",
            "dst": wallet.address,
            "amount": MINT_REWARD,
            "numbers": numbers,
            "seed": seed,
            "nonce": str(nonce),
            "pub": pub,
            "sig": sig,
            "msg": msg.hex(),
        }

        if recycled:
            tx["recycled"] = True

        if host:
            tx["host"] = host

        if ref:
            tx["ref"] = ref

        txid = hashlib.sha256(
            json.dumps(tx, sort_keys=True).encode()
        ).hexdigest()

        if self.admissao is not None:
            added = self.admissao(txid, tx)[0]
        else:
            added = self.mempool.add(txid, tx)

        if not added:
            return {"status": "mempool_rejected", "attempts": attempts}

        return {
            "status": "win",
            "number": sorteio_do_seed(seed, phase),
            "reward": MINT_REWARD,
            "phase": phase["phase"],
            "attempts": attempts,
            "confirmed": False,
        }
