"""Peer list helpers."""

import random
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import requests
import logging
import hashlib
import json

from network.safety import is_safe_peer_url, post_json_resposta

logging.basicConfig(level=logging.INFO)

GOSSIP_MAX_TENTATIVAS = 30


class P2PNetwork:
    def __init__(self, mempool, peers: list):
        self.mempool = mempool
        self.peers = peers
        self.running = True

        self.sent_cache = set()
        self.tentativas = {}

        t = threading.Thread(target=self._gossip_loop, daemon=True)
        t.start()


    GOSSIP_FANOUT = 24
    GOSSIP_TRABALHADORES = 8

    def _enviar_a(self, peer, payload):
        if not is_safe_peer_url(peer):
            return False
        try:
            codigo, corpo = post_json_resposta(f"{peer}/api/v1/p2p/tx", payload, timeout=3)
            if not (200 <= codigo < 300) or corpo is None:
                return False
            return corpo.get("status") is True or corpo.get("motivo") == "duplicada"
        except Exception:
            return False

    def broadcast_tx(self, txid: str, tx: dict):
        payload = {"txid": txid, "tx": tx}
        peers = list(self.peers)
        if len(peers) > self.GOSSIP_FANOUT:
            peers = random.sample(peers, self.GOSSIP_FANOUT)
        if not peers:
            return 0
        with ThreadPoolExecutor(max_workers=self.GOSSIP_TRABALHADORES) as pool:
            return sum(1 for ok in pool.map(lambda p: self._enviar_a(p, payload), peers) if ok)


    def _gossip_loop(self):
        while self.running:

            time.sleep(10)
            self._rodada_gossip()

    def _rodada_gossip(self):
        pool = self.mempool.all()

        for txid, wrapper in pool.items():

            if txid in self.sent_cache:
                continue

            entregues = self.broadcast_tx(txid, wrapper["tx"])
            tentativas = self.tentativas.get(txid, 0) + 1
            if entregues > 0 or tentativas >= GOSSIP_MAX_TENTATIVAS:
                self.sent_cache.add(txid)
                self.tentativas.pop(txid, None)
            else:
                self.tentativas[txid] = tentativas

        self.sent_cache &= set(pool.keys())
        self.tentativas = {k: v for k, v in self.tentativas.items() if k in pool}
