"""HTTP API and web pages served by the node."""

import json
import re
import collections
import threading
import random
import os
import time
import hashlib
from pathlib import Path
from collections import defaultdict, deque

from release import self_check as _conferir_versao
_conferir_versao.ao_ligar()

from fastapi import FastAPI, Request, Query
from fastapi.responses import JSONResponse, RedirectResponse, PlainTextResponse
from fastapi.templating import Jinja2Templates
from starlette.responses import FileResponse
from web.bodylimit import BodySizeLimitMiddleware
from web.security import CabecalhosDeSeguranca, csp as _csp
from ledger.limits import MAX_BODY_BYTES_DEFAULT, MAX_BODY_BYTES_BLOCK
from fastapi.middleware.cors import CORSMiddleware

from wallet.wallet import Wallet
from ledger.ledger import Ledger, is_valid_address_format, BLOCKS_FILE
from network.safety import MAX_RESP_BYTES_SNAPSHOT
from ledger.chain import Blockchain, MAX_TX_PER_BLOCK, MSG_BLOCO_ORFAO
from ledger.block import Block
from ledger.phases import MICRO_PER_COIN
from ledger.mempool import Mempool, chave_prioridade
from ledger import pq, producers as produtores, rules_v2 as regras_v2, snapshot as retrato
from ledger import win_check as vitoria

from p2p.node import P2PNode
from network.bootstrap import bootstrap_from_peers, bootstrap_from_copy

import protocol
from config.loader import NodeConfig

BASE_DIR = Path(__file__).resolve().parent.parent
LEDGER_DIR = BASE_DIR / "ledger"
PEERS_FILE = BASE_DIR / "p2p" / "peers.json"

templates = Jinja2Templates(directory=str(BASE_DIR / "web" / "templates"))

APOIO_BITCOIN = "bc1qv68mpk5zhwlm3lhu2apvxthjdcv3d40446cesx"
templates.env.globals["apoio_bitcoin"] = APOIO_BITCOIN


def _pagina(request, nome, contexto, embutivel=False):
    resp = templates.TemplateResponse(request, nome, contexto)
    resp.headers["Content-Security-Policy"] = _csp(resp.body, embutivel=embutivel)
    return resp

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

app.add_middleware(
    BodySizeLimitMiddleware,
    default=MAX_BODY_BYTES_DEFAULT,
    limits={"/p2p/block": MAX_BODY_BYTES_BLOCK},
)

_STATIC_DIR = (BASE_DIR / "web" / "static").resolve()
_RE_ESTATICO = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,80}(?:/[A-Za-z0-9_-][A-Za-z0-9._-]{0,80}){0,2}")


_DISPOSITIVOS_WINDOWS = frozenset(["CON", "PRN", "AUX", "NUL"] + ["COM%d" % i for i in range(1, 10)] + ["LPT%d" % i for i in range(1, 10)])


@app.get("/static/{caminho:path}")
def estatico(caminho: str):
    if _RE_ESTATICO.fullmatch(caminho) is None or any(
            nivel.split(".")[0].upper() in _DISPOSITIVOS_WINDOWS for nivel in caminho.split("/")):
        return PlainTextResponse("Not Found", status_code=404)
    alvo = _STATIC_DIR / caminho
    try:
        alvo_real = alvo.resolve()
        if not alvo_real.is_file() or _STATIC_DIR not in alvo_real.parents:
            return PlainTextResponse("Not Found", status_code=404)
    except OSError:
        return PlainTextResponse("Not Found", status_code=404)
    return FileResponse(str(alvo_real))


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

app.add_middleware(CabecalhosDeSeguranca)

node_config = NodeConfig.load()


def load_peers(prioritarios=()):
    from network.safety import url_peer_bem_formada
    seeds = [u for u in prioritarios if url_peer_bem_formada(u)]
    try:
        with open(PEERS_FILE) as f:
            dados = json.load(f)
        if not isinstance(dados, list):
            return seeds
        bons = [u for u in dados if url_peer_bem_formada(u)]
        return (seeds + [u for u in bons if u not in seeds])[:200]
    except Exception:
        return seeds


def get_local_height():
    try:
        with open(LEDGER_DIR / "blocks.jsonl") as f:
            return sum(1 for linha in f if linha.strip()) - 1
    except Exception:
        return 0


from ledger.data_lock import adquirir as _adquirir_pasta_de_dados
_adquirir_pasta_de_dados()

local_height = get_local_height()

from p2p.node import SEED_NODES as _SEED_NODES_INICIAIS
_peers_iniciais = load_peers(_SEED_NODES_INICIAIS)
try:
    with open(PEERS_FILE) as _f:
        _no_arquivo = json.load(_f)
except Exception:
    _no_arquivo = None
_mudou = _no_arquivo != _peers_iniciais
if _mudou:
    with open(PEERS_FILE, "w") as f:
        json.dump(_peers_iniciais, f)

if local_height < 5:
    peers = load_peers(_SEED_NODES_INICIAIS)

    if peers:
        print("[BOOTSTRAP] Local chain too small, bootstrapping...")
        _baixou = bootstrap_from_peers(peers)
    else:
        print("[BOOTSTRAP] No peers available")
        _baixou = False
    if not _baixou:
        bootstrap_from_copy()


ledger = Ledger()
chain = Blockchain()

from ledger.consistency import conferir as _conferir_ledger_com_consenso
_conferir_ledger_com_consenso(ledger, chain)

mempool = Mempool()

p2p = P2PNode(mempool=mempool, chain=chain, ledger=ledger)


@app.get("/favicon.ico")
def favicon_raiz(request: Request):
    if not check_rate_limit("/favicon.ico", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    return RedirectResponse("/static/favicon.ico")


@app.get("/")
def home(request: Request):
    if not check_rate_limit("/", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    tip = chain.tip()
    return _pagina(request, "home.html", {
        "phase": ledger.get_phase(),
        "total_emitted": ledger.get_total_emitted(),
        "total_mined": ledger.get_total_mined(),
        "max": 100_000_000,
        "height": tip["height"],
        "last_block_ago": _ha_quanto(tip.get("timestamp", 0)),
    })


def _ha_quanto(ts):
    """How long ago the newest block was, in short English (for the home page)."""
    s = max(0, int(time.time() - float(ts or 0)))
    if s < 60:
        return "under 1 min ago"
    if s < 3600:
        return "%d min ago" % (s // 60)
    if s < 86400:
        return "%d h ago" % (s // 3600)
    d = s // 86400
    return "%d day%s ago" % (d, "" if d == 1 else "s")


@app.get("/wallet")
def wallet_page(request: Request):
    return widget(request)


def _para_a_carteira():
    return RedirectResponse("/wallet", status_code=303)


for _caminho in ("/create_wallet", "/access_wallet", "/dashboard", "/mine", "/send", "/logout"):
    app.get(_caminho)(_para_a_carteira)
    app.post(_caminho)(_para_a_carteira)


RATE_LIMIT = {
    "/api/v1/p2p/tx": (30, 10),
    "/api/v1/mint": (30, 10),
    "/p2p/block/get": (120, 10),
    "/api/v1/p2p/tx:mint": (5, 10),
    "/p2p/block": (10, 10),
    "/p2p/peers": (10, 30),
    "/": (30, 10),
    "/create_wallet": (10, 10),
    "/access_wallet": (10, 10),
    "/dashboard": (30, 10),
    "/mine": (10, 10),
    "/send": (10, 10),
    "/api/v1/status": (30, 10),
    "/api/v1/mining_info": (60, 10),
    "/api/v1/mint_status": (120, 10),
    "/api/v1/block": (30, 10),
    "/api/v1/blocks": (30, 10),
    "/api/v1/mempool": (30, 10),
    "/api/v1/address": (60, 10),
    "/api/v1/snapshot": (5, 60),
    "/explorer": (30, 10),
    "/widget": (30, 10),
    "/host-guide": (30, 10),
    "/supporters": (30, 10),
    "/about": (30, 10),
    "/llms.txt": (30, 10),
    "/robots.txt": (30, 10),
    "/sitemap.xml": (30, 10),
    "/api/v1/tx": (30, 10),
    "/api/v1/win": (10, 10),
    "/api/v1/transactions": (30, 10),
    "/logout": (10, 10),
    "/p2p/chain/head": (30, 10),
    "/p2p/chain/block": (120, 10),
    "/p2p/chain/blocks": (30, 10),
    "/p2p/state": (20, 10),
    "/favicon.ico": (30, 10),
}

rate_state = defaultdict(lambda: deque())
MAX_RATE_STATE_KEYS = 20_000
RATE_STATE_TRIM_BATCH = 2_000
_rate_lock = threading.Lock()


# Addresses that skip the request limits, set by the node operator (for example a service polling its
# own node): AMEIXA_RATE_LIMIT_EXEMPT="127.0.0.1,::1". Empty by default.
RATE_LIMIT_EXEMPT = frozenset(
    x.strip() for x in os.environ.get("AMEIXA_RATE_LIMIT_EXEMPT", "").split(",") if x.strip())


def check_rate_limit(path: str, ip: str):
    if not RATE_LIMIT or not node_config.data.get("enable_rate_limit", True):
        return True
    if ip in RATE_LIMIT_EXEMPT:
        return True

    if path not in RATE_LIMIT:
        return True

    limit, window = RATE_LIMIT[path]

    with _rate_lock:
        now = time.time()

        q = rate_state[(path, ip)]

        while q and q[0] < now - window:
            q.popleft()

        if len(q) >= limit:
            return False

        q.append(now)

        if len(rate_state) > MAX_RATE_STATE_KEYS:
            sobra = len(rate_state) - MAX_RATE_STATE_KEYS + RATE_STATE_TRIM_BATCH
            mais_paradas = sorted(rate_state.items(), key=lambda kv: kv[1][-1] if kv[1] else 0)[:sobra]
            for chave, _ in mais_paradas:
                if chave != (path, ip):
                    del rate_state[chave]

        return True


AUTO_MINER_INTERVAL = 5

_PRODUCER_KEY = os.environ.get("AMEIXA_PRODUCER_KEY") or None
PRODUCER_WALLET = Wallet.from_seed(_PRODUCER_KEY) if _PRODUCER_KEY else None
PRODUCER_ADDRESS = PRODUCER_WALLET.address if PRODUCER_WALLET else None

RECUO_MINT_ALHEIO = (2.0, 7.0)

MIN_INTERVALO_BLOCO = 2.0
_ultimo_bloco_em = [0.0]

ESPERA_CONFIRMACAO_S = 8.0
MAX_ESPERANDO = 24
_resultados = collections.OrderedDict()
_resultados_cond = threading.Condition()
_esperando = threading.BoundedSemaphore(MAX_ESPERANDO)


def _anotar_resultado(txid, ok, altura=None, motivo=None):
    with _resultados_cond:
        _resultados[txid] = {"ok": ok, "altura": altura, "motivo": motivo}
        while len(_resultados) > 2000:
            _resultados.popitem(last=False)
        _resultados_cond.notify_all()


def _aguardar_resultado(txid, limite_s):
    fim = time.monotonic() + limite_s
    with _resultados_cond:
        while txid not in _resultados:
            resta = fim - time.monotonic()
            if resta <= 0:
                return None
            _resultados_cond.wait(timeout=resta)
        return _resultados[txid]


_build_lock = threading.Lock()
_visto_em = {}


MAX_VISTO_EM = 5000


def _pronta_para_montar(txid, tx, agora):
    if tx.get("type") not in ("mint", "mint2"):
        return True
    if len(_visto_em) >= MAX_VISTO_EM and txid not in _visto_em:
        for k in sorted(_visto_em, key=lambda k: _visto_em[k][0])[:MAX_VISTO_EM // 10]:
            _visto_em.pop(k, None)
    visto, recuo = _visto_em.setdefault(
        txid, (agora, random.uniform(*RECUO_MINT_ALHEIO)))
    return agora - visto >= recuo


def _pode_montar():
    return PRODUCER_WALLET is not None


def _ciclo_de_bloco(imediato_txid=None, imediatos=()):
    imediatos = set(imediatos)
    if imediato_txid is not None:
        imediatos.add(imediato_txid)
    with _build_lock:
        ledger._rebuild_from_chain()
        mempool.reload_from_disk()
        mempool.purge_expired()
        if not _pode_montar():
            return
        pool = mempool.all()
        if not pool:
            return
        if not imediatos and time.monotonic() - _ultimo_bloco_em[0] < MIN_INTERVALO_BLOCO:
            return
        agora = time.time()
        sorted_items = sorted(pool.items(), key=chave_prioridade)
        prontos = ([it for it in sorted_items if it[0] in imediatos]
                   + [it for it in sorted_items
                      if it[0] not in imediatos and _pronta_para_montar(it[0], it[1]["tx"], agora)])
        selected_items = prontos[:MAX_TX_PER_BLOCK]
        if not selected_items:
            return
        escolhidos = {t for t, _ in selected_items}
        sobraram = [t for t in imediatos if t in pool and t not in escolhidos]
        txs = [wrapper["tx"] for _, wrapper in selected_items]
        print("[AUTO-MINER] assembling block... txs=", len(txs))
        with p2p._rec():
            block, rejected = chain.add_block(txs, producer_wallet=PRODUCER_WALLET)
            rejeitados_ids = []
            for tx, reason in rejected:
                print("[AUTO-MINER] transaction rejected (removed from mempool):", reason)
                _rid = hashlib.sha256(json.dumps(tx, sort_keys=True).encode()).hexdigest()
                rejeitados_ids.append(_rid)
                _anotar_resultado(_rid, False, motivo=reason)
            if rejeitados_ids:
                mempool.remove_many(rejeitados_ids)
            if block is None:
                return
            ledger._rebuild_from_chain()
            entraram = [hashlib.sha256(json.dumps(tx, sort_keys=True).encode()).hexdigest() for tx in block.txs]
            mempool.remove_many(entraram)
        _ultimo_bloco_em[0] = time.monotonic()
        for txid in entraram:
            _visto_em.pop(txid, None)
            _anotar_resultado(txid, True, altura=block.height)
        p2p.broadcast_block(block)
        print(f"[AUTO-MINER] Block {block.height} mined txs={len(block.txs)}")
        for t in sobraram:
            _montar_agora(t)


def auto_block_loop():
    while True:
        try:
            time.sleep(AUTO_MINER_INTERVAL)
            if len(_visto_em) > 5000:
                _visto_em.clear()
            _ciclo_de_bloco()
        except Exception as e:
            print("[AUTO-MINER][ERROR]:", repr(e))


MAX_IMEDIATOS = 1000
_imediatos = collections.OrderedDict()
_imediatos_lock = threading.Lock()
_sinal_montagem = threading.Event()
_montagem_stats = {"ciclos": 0, "descartados": 0}


def _montar_agora(txid):
    with _imediatos_lock:
        _imediatos[txid] = True
        while len(_imediatos) > MAX_IMEDIATOS:
            _imediatos.popitem(last=False)
            _montagem_stats["descartados"] += 1
    _sinal_montagem.set()


def _trabalhador_montagem():
    while True:
        _sinal_montagem.wait()
        resta = _ultimo_bloco_em[0] + MIN_INTERVALO_BLOCO - time.monotonic()
        if resta > 0:
            time.sleep(min(resta, MIN_INTERVALO_BLOCO))
        _sinal_montagem.clear()
        with _imediatos_lock:
            lote = list(_imediatos)
            _imediatos.clear()
        if not lote:
            continue
        try:
            _montagem_stats["ciclos"] += 1
            _ciclo_de_bloco(imediatos=lote)
        except Exception as e:
            print("[AUTO-MINER][ERROR]:", repr(e))


threading.Thread(target=_trabalhador_montagem, daemon=True).start()


threading.Thread(target=auto_block_loop, daemon=True).start()


@app.get("/api/v1/status")
def status(request: Request):
    if not check_rate_limit("/api/v1/status", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    return {
        "height": chain.height,
        "supply": ledger.get_total_emitted(),
        "phase": ledger.get_phase(),
        "network": protocol.NETWORK_ID,
        "protocol_version": protocol.PROTOCOL_VERSION,
        "frozen": protocol.FROZEN,
        "freeze_height": protocol.FREEZE_HEIGHT,
    }


MINING_INFO_CACHE_S = 0.5
_mining_info_cache = {"t": 0.0, "payload": None}


@app.get("/api/v1/mining_info")
def mining_info(request: Request):
    if not check_rate_limit("/api/v1/mining_info", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    agora_m = time.monotonic()
    em_cache = _mining_info_cache
    if em_cache["payload"] is not None and agora_m - em_cache["t"] < MINING_INFO_CACHE_S:
        return em_cache["payload"]
    tip, phase, pow_bits_efetivo, reciclada, janela, recentes, janela_bits = chain.parametros_de_mineracao_completos()
    payload = {
        "prev_hash": tip["hash"],
        "window": janela,
        "recent": list(recentes) if janela else [],
        "phase": phase["phase"],
        "range": phase["range"],
        "pow_bits": pow_bits_efetivo,
        "base_pow_bits": phase["pow_bits"],
        "recycled": reciclada,
        "cooldown_seconds": phase["cooldown_seconds"],
        "fee_bps": phase["fee_bps"],
        "host_bonus_bps": phase["host_bonus_bps"],
        "network": protocol.NETWORK_ID,
        "genesis_hash": chain.genesis,
    }
    if janela_bits is not None and len(janela_bits[1]) == len(recentes):
        # bits of each base of the window (same order as `recent`) and the largest slack of an older
        # base below `pow_bits`
        payload["ref_slack_bits"], payload["recent_bits"] = janela_bits
    proxima = tip["height"] + 1
    if produtores.v22(proxima):
        payload["v22"] = True
        payload["v2_only_wins"] = produtores.so_v2_recebe_vitoria(proxima)
        payload["daily_off"] = produtores.ml_dsa_desligado(proxima)
        payload["tip"] = produtores.gorjeta(proxima)
    m = _molde_publico(proxima)
    if m is not None:
        payload["template"] = m
    em_cache["t"], em_cache["payload"] = agora_m, payload
    return payload


def _molde_publico(proxima):
    """Template of the next height, signed by this node's producer key: a win mined on it only weighs in a
    block of this producer with these same ordinary transactions."""
    from ledger import template as _molde
    if not produtores.molde(proxima):
        return None
    try:
        pool = sorted(mempool.all().items(), key=chave_prioridade)
        m = chain.molde_para_mineracao(PRODUCER_ADDRESS, [w["tx"] for _t, w in pool])
    except Exception:
        return None
    if m is None:
        return None
    if PRODUCER_WALLET is not None and "template_sig" not in m:
        m["template_pub"] = PRODUCER_WALLET.pub_hex()
        m["template_sig"] = _molde.assinar(PRODUCER_WALLET.signing_key, bytes.fromhex(m["template_id"]))
    return {k: m[k] for k in ("ref", "template_height", "template_producer", "commons_root", "template_id", "template_pub", "template_sig")
            if k in m}


@app.get("/api/v1/block/{h}")
def api_block(h: int, request: Request):
    if not check_rate_limit("/api/v1/block", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    blk = chain.get_block_by_height(h)
    if not blk:
        return JSONResponse(status_code=404, content={"error": "not found"})
    return blk


@app.get("/api/v1/blocks")
def api_blocks(request: Request):
    if not check_rate_limit("/api/v1/blocks", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    # the last 50, or fewer if they exceed MAX_BYTES_POR_LOTE (always at least the tip)
    cadeia = chain.get_best_chain()
    saida, usado = [], 0
    for h in range(len(cadeia) - 1, max(-1, len(cadeia) - 51), -1):
        blk = cadeia[h]
        usado += len(json.dumps(blk))
        if saida and usado > MAX_BYTES_POR_LOTE:
            break
        saida.append(blk)
    return {"blocks": saida[::-1]}


@app.get("/api/v1/mempool")
def api_mempool(request: Request):
    if not check_rate_limit("/api/v1/mempool", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    return mempool.all()


ADDRESS_TXS_PADRAO = 50
ADDRESS_TXS_MAXIMO = 200


@app.get("/api/v1/address/{addr}")
def api_address(addr: str, request: Request, limit: int = ADDRESS_TXS_PADRAO, offset: int = 0):
    if not check_rate_limit("/api/v1/address", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})

    if not regras_v2.endereco_valido(addr):
        return JSONResponse(status_code=404, content={"error": "not a valid address"})

    limit = max(1, min(limit, ADDRESS_TXS_MAXIMO))
    offset = max(0, min(offset, 1 << 53))
    total, pagina = ledger.get_address_history_page(addr, limit, offset)
    topo = chain.height
    pagina = [dict(e, txid=regras_v2.txid(e["tx"]), confirmations=max(0, topo - e["height"] + 1)) for e in pagina]

    return {
        "address": addr,
        "tip_height": topo,
        "balance": ledger.get_balance(addr),
        "balance_micro": ledger.get_balance_micro(addr),
        "nonce": ledger.get_nonce(addr),
        **({"registered": chain.chaves_registradas(addr) is not None} if pq.is_v2_address(addr) else {}),
        "tx_count": total,
        "limit": limit,
        "offset": offset,
        "txs": pagina,
    }


@app.get("/api/v1/snapshot")
def api_snapshot(request: Request):
    if not check_rate_limit("/api/v1/snapshot", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    try:
        from ledger import chain_file as arquivo_cadeia
        tamanho = arquivo_cadeia.tamanho(BLOCKS_FILE)
    except OSError:
        tamanho = 0
    if tamanho > MAX_RESP_BYTES_SNAPSHOT:
        return JSONResponse(status_code=413, content={"error": "chain too large for a full snapshot; use /p2p/chain/blocks"})
    try:
        return {
            "height": chain.height,
            "blocks": list(chain.get_best_chain()),
        }
    except Exception:
        return JSONResponse(status_code=500, content={"error": "internal error"})


@app.get("/explorer")
def explorer(request: Request):
    if not check_rate_limit("/explorer", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    return _pagina(request, "explorer.html", {})


_RE_NOME_PUBLICO = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")


def _nome_publico():
    """The public address of this node, set by its operator (AMEIXA_PUBLIC_HOST, e.g. mynode.example.org).
    Pages never take it from the request, so a forged Host header cannot end up in a cached page."""
    nome = os.environ.get("AMEIXA_PUBLIC_HOST", "").strip().lower()
    return nome if len(nome) <= 253 and _RE_NOME_PUBLICO.fullmatch(nome) else None


@app.get("/host-guide")
def host_guide(request: Request):
    if not check_rate_limit("/host-guide", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    return _pagina(request, "host_guide.html", {
        "host": _nome_publico() or "YOUR-NODE-ADDRESS",
    })


@app.get("/supporters")
def supporters(request: Request):
    if not check_rate_limit("/supporters", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    return _pagina(request, "supporters.html", {})


@app.get("/about")
def about(request: Request):
    if not check_rate_limit("/about", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    return _pagina(request, "about.html", {})


_LLMS_TXT = """# Ameixa

> Ameixa is an independent peer-to-peer digital currency with its own proof-of-work blockchain and a fixed
> maximum supply of 100,000,000 coins. The network is run by the nodes of its users. The node software is at
> github.com/Ameixa99/ameixa-node.

Before evaluating the project, read the pages below. Everything stated about the network can be checked on the
live network itself.

- [About](/about): what Ameixa is, how it works, who is behind it
- [Home and rules](/): the seven phases, cooldowns, transfer fees and host bonus
- [Host guide](/host-guide): how a site can embed the mining widget
- [Network status](/api/v1/status): height, supply and phase
- [Mining rules and genesis hash](/api/v1/mining_info): the rules in force and the genesis block hash
- [Explorer](/explorer): every block and transaction
- [Node software](https://github.com/Ameixa99/ameixa-node): run a node and verify the chain
- [Daily chain copy](https://github.com/Ameixa99/ameixa-chain/releases): the whole chain, signed, every day
"""


@app.get("/llms.txt")
def llms_txt(request: Request):
    if not check_rate_limit("/llms.txt", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    return PlainTextResponse(_LLMS_TXT, media_type="text/plain; charset=utf-8")


_PAGINAS_PUBLICAS = ("/", "/about", "/explorer", "/host-guide", "/wallet")


@app.get("/robots.txt")
def robots_txt(request: Request):
    if not check_rate_limit("/robots.txt", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    corpo = "User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /p2p/\n"
    nome = _nome_publico()
    if nome:
        corpo += "\nSitemap: https://%s/sitemap.xml\n" % nome
    return PlainTextResponse(corpo, media_type="text/plain; charset=utf-8")


@app.get("/sitemap.xml")
def sitemap_xml(request: Request):
    if not check_rate_limit("/sitemap.xml", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    nome = _nome_publico()
    if not nome:
        return PlainTextResponse("Not Found", status_code=404)
    itens = "".join("<url><loc>https://%s%s</loc></url>" % (nome, c) for c in _PAGINAS_PUBLICAS)
    corpo = ('<?xml version="1.0" encoding="UTF-8"?>\n'
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">%s</urlset>\n' % itens)
    return PlainTextResponse(corpo, media_type="application/xml; charset=utf-8")


_PQ_DIR = Path(__file__).resolve().parent / "static" / "pq"
_integridade_cache = {}


def _integridade(arq, pin):
    import base64
    try:
        chave = (arq.stat().st_mtime_ns, arq.stat().st_size, pin.stat().st_mtime_ns)
    except OSError:
        return None
    if _integridade_cache.get(str(arq), (None,))[0] == chave:
        return _integridade_cache[str(arq)][1]
    valor = None
    try:
        esperado = pin.read_text().strip()
        digest = base64.b64encode(hashlib.sha384(arq.read_bytes()).digest()).decode()
        if esperado == "sha384-" + digest:
            valor = esperado
    except OSError:
        valor = None
    _integridade_cache[str(arq)] = (chave, valor)
    return valor


def _pq_integridade():
    return _integridade(_PQ_DIR / "ameixa-pq.min.js", _PQ_DIR / "ameixa-pq.sha384")


@app.get("/widget")
def widget(request: Request):
    if not check_rate_limit("/widget", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    return _pagina(request, "widget.html", {
        "node_producer": PRODUCER_ADDRESS or "",
        "pq_integrity": _pq_integridade(),
    }, embutivel=True)


@app.get("/api/v1/tx/{txid}")
def api_tx(txid: str, request: Request):
    if not check_rate_limit("/api/v1/tx", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})

    if len(txid) != 64:
        return JSONResponse(status_code=404, content={"error": "not found"})

    ledger._rebuild_from_chain()
    altura = ledger.get_tx_height(txid)
    if altura is None:
        return JSONResponse(status_code=404, content={"error": "not found"})

    blk = chain.get_block_by_height(altura)
    if blk is not None:
        for tx in blk.get("txs", []):
            if regras_v2.txid(tx) == txid:
                return {"txid": txid, "height": blk["height"], "block_hash": blk["hash"],
                        "confirmations": max(0, chain.height - blk["height"] + 1), "tx": tx}

    return JSONResponse(status_code=404, content={"error": "not found"})


_vitorias_conferidas = collections.OrderedDict()
VITORIAS_CONFERIDAS_MAX = 2000
_vitorias_lock = threading.Lock()


@app.get("/api/v1/win/{txid}")
def api_win(txid: str, request: Request):
    """Public win verifier: every value the rules check for a win in the best chain (template, producer
    signature, seed, phase, drawn and picked number, weight), recomputed by this node. Read only."""
    if not check_rate_limit("/api/v1/win", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    if len(txid) != 64 or any(c not in "0123456789abcdef" for c in txid):
        return JSONResponse(status_code=404, content={"error": "not found"})
    ledger._rebuild_from_chain()
    altura = ledger.get_tx_height(txid)
    if altura is None:
        return JSONResponse(status_code=404, content={"error": "not found"})
    blk = chain.get_block_by_height(altura)
    if blk is None:
        return JSONResponse(status_code=404, content={"error": "not found"})
    chave = (txid, blk["hash"])
    with _vitorias_lock:
        guardado = _vitorias_conferidas.get(chave)
    if guardado is None:
        guardado = vitoria.check(chain, altura, txid)
        if guardado is None:
            return JSONResponse(status_code=404, content={"error": "not a win"})
        with _vitorias_lock:
            _vitorias_conferidas[chave] = guardado
            while len(_vitorias_conferidas) > VITORIAS_CONFERIDAS_MAX:
                _vitorias_conferidas.popitem(last=False)
    return dict(guardado, confirmations=max(0, chain.height - altura + 1))


@app.get("/api/v1/win/{height}/{index}")
def api_win_no_bloco(height: int, index: int, request: Request):
    """The same, for the transaction at position `index` (from 0) of the block at `height`."""
    if not check_rate_limit("/api/v1/win", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    blk = chain.get_block_by_height(height)
    if blk is None:
        return JSONResponse(status_code=404, content={"error": "not found"})
    chave = (height, index, blk["hash"])
    with _vitorias_lock:
        guardado = _vitorias_conferidas.get(chave)
    if guardado is None:
        guardado = vitoria.check(chain, height, index=index)
        if guardado is None:
            return JSONResponse(status_code=404, content={"error": "not a win"})
        with _vitorias_lock:
            _vitorias_conferidas[chave] = guardado
            while len(_vitorias_conferidas) > VITORIAS_CONFERIDAS_MAX:
                _vitorias_conferidas.popitem(last=False)
    return dict(guardado, confirmations=max(0, chain.height - height + 1))


TRANSACTIONS_BLOCOS_MAXIMO = 100


@app.get("/api/v1/transactions")
def api_transactions(request: Request, from_height: int = 0, blocks: int = TRANSACTIONS_BLOCOS_MAXIMO):
    """Every transaction in the blocks from `from_height` on (up to 100 blocks or about 6 MB per call,
    whichever comes first; always at least one block), with its block hash and confirmations: lets a
    service follow deposits block by block instead of polling addresses. The next call starts at
    `next_height`. A node that does not keep the transactions of those blocks answers 404 "pruned"."""
    if not check_rate_limit("/api/v1/transactions", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    cadeia = chain.get_best_chain()
    topo = len(cadeia) - 1
    inicio = max(0, from_height)
    fim = min(topo, inicio + max(1, min(blocks, TRANSACTIONS_BLOCOS_MAXIMO)) - 1)
    itens, usado, proximo = [], 0, inicio
    for h in range(inicio, fim + 1):
        blk = cadeia[h]
        if blk.get("pruned") is True:
            if h > inicio:
                break
            return JSONResponse(status_code=404, content={"error": "pruned", "base": _base_local()})
        usado += len(json.dumps(blk))
        if h > inicio and usado > MAX_BYTES_POR_LOTE:
            break
        for tx in blk.get("txs", []):
            itens.append({"txid": regras_v2.txid(tx), "height": h, "block_hash": blk["hash"],
                          "confirmations": topo - h + 1, "tx": tx})
        proximo = h + 1
    return {"tip_height": topo, "from_height": inicio, "to_height": proximo - 1 if inicio <= topo else None,
            "next_height": proximo, "transactions": itens}


@app.get("/p2p/peers")
def p2p_peers(request: Request):
    ip = request.client.host

    if not check_rate_limit("/p2p/peers", ip):
        return JSONResponse(status_code=429, content={"error": "rate limited"})

    return {"peers": p2p.list_peers()}


@app.post("/p2p/peers")
def p2p_add_peer(payload: dict, request: Request):
    if not check_rate_limit("/p2p/peers", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})

    url = payload.get("url")

    if not isinstance(url, str) or not url:
        return JSONResponse(status_code=400, content={"error": "missing or invalid url"})

    ok = p2p.add_peer(url)

    if not ok:
        return JSONResponse(status_code=400, content={"error": "unsafe or invalid peer url"})

    return {"status": "ok"}


@app.get("/p2p/chain/head")
def p2p_chain_head(request: Request):
    if not check_rate_limit("/p2p/chain/head", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    with chain.lock:
        tip = chain.tip()
        acum = chain._acumulado(tip["hash"])
    return {
        "height": tip["height"],
        "hash": tip["hash"],
        "difficulty": tip.get("difficulty", 1),
        "work": acum[0],
        "template_work": acum[3],
    }


MAX_BLOCOS_POR_LOTE = 200
MAX_BYTES_POR_LOTE = 6 * 1024 * 1024


@app.get("/p2p/chain/blocks")
def p2p_chain_blocks(request: Request, inicio: int = Query(0, alias="from"), limit: int = 50):
    if not check_rate_limit("/p2p/chain/blocks", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    if inicio < 0 or limit < 1:
        return JSONResponse(status_code=400, content={"error": "invalid range"})
    limit = min(limit, MAX_BLOCOS_POR_LOTE)
    cadeia = chain.get_best_chain()
    fim = min(len(cadeia), inicio + limit)
    saida, usado = [], 0
    for blk in cadeia[inicio:fim]:
        if blk.get("pruned") is True:
            if saida:
                break
            return JSONResponse(status_code=404, content={"error": "pruned", "base": _base_local()})
        tam = len(json.dumps(blk))
        if saida and usado + tam > MAX_BYTES_POR_LOTE:
            break
        saida.append(blk)
        usado += tam
    return saida


@app.get("/p2p/state")
def p2p_estados(request: Request):
    """State snapshots this node can serve for fast start (height and block hash)."""
    if not check_rate_limit("/p2p/state", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    return {"snapshots": retrato.disponiveis()}


@app.get("/p2p/state/{block_hash}")
def p2p_estado(block_hash: str, request: Request, page: int = 0):
    """One page of the snapshot at that block. The new node checks the whole snapshot against the
    state_root of the header before using it."""
    if not check_rate_limit("/p2p/state", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    r = retrato.ler(block_hash)
    if r is None:
        return JSONResponse(status_code=404, content={"error": "not found"})
    if page < 0 or page * retrato.POR_PAGINA >= max(1, len(r["accounts"])) and page > 0:
        return JSONResponse(status_code=400, content={"error": "invalid page"})
    return retrato.pagina(r, page)


@app.get("/p2p/chain/block/{h}")
def p2p_chain_block(h: int, request: Request):
    if not check_rate_limit("/p2p/chain/block", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    blk = chain.get_block_by_height(h)
    if not blk or blk.get("pruned") is True:
        return JSONResponse(status_code=404, content={"error": "not found"})
    return blk


def _base_local():
    r = retrato.ler_base()
    return r["height"] if r else None


MAX_CABECALHOS_POR_LOTE = 2000


@app.get("/p2p/chain/headers")
def p2p_chain_headers(request: Request, inicio: int = Query(0, alias="from"), limit: int = 2000):
    """Headers only (no transactions), for a new node to check the work of the chain before
    starting from a state snapshot."""
    if not check_rate_limit("/p2p/chain/blocks", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    if inicio < 0 or limit < 1:
        return JSONResponse(status_code=400, content={"error": "invalid range"})
    cadeia = chain.get_best_chain()
    fim = min(len(cadeia), inicio + min(limit, MAX_CABECALHOS_POR_LOTE))
    saida = []
    for blk in cadeia[inicio:fim]:
        saida.append(blk if blk.get("pruned") is True else Block.from_dict(blk).cabecalho_podado())
    return saida


def _tratar_tx(payload, request, de_usuario):
    ip = request.client.host

    rota = "/api/v1/mint" if de_usuario else "/api/v1/p2p/tx"
    if not check_rate_limit(rota, ip):
        return JSONResponse(status_code=429, content={"error": "rate limited"})

    tx = payload.get("tx")

    if not isinstance(tx, dict):
        return JSONResponse(status_code=400, content={"error": "invalid payload"})

    if tx.get("type") in ("mint", "mint2") and not check_rate_limit("/api/v1/p2p/tx:mint", ip):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    if p2p._is_banned("ip:" + str(ip), usuario=True):
        return JSONResponse(status_code=429, content={"error": "origem_bloqueada"})

    try:
        txid = hashlib.sha256(json.dumps(tx, sort_keys=True).encode()).hexdigest()
    except (TypeError, ValueError):
        return JSONResponse(status_code=400, content={"error": "invalid payload"})

    ok, motivo = p2p.admitir_tx(txid, tx, peer="ip:" + str(ip), usuario=de_usuario)

    if ok and tx.get("type") in ("mint", "mint2") and de_usuario and PRODUCER_ADDRESS:
        _montar_agora(txid)
        res = None
        if _esperando.acquire(blocking=False):
            try:
                res = _aguardar_resultado(txid, ESPERA_CONFIRMACAO_S)
            finally:
                _esperando.release()
        if res is not None and not res["ok"]:
            return {"status": False, "confirmado": False, "txid": txid, "motivo": res["motivo"] or "recusada_na_montagem"}
        if res is not None:
            return {"status": True, "confirmado": True, "txid": txid, "altura": res["altura"], "motivo": None}
        return {"status": True, "confirmado": False, "txid": txid, "motivo": "aguardando_bloco"}
    elif ok:
        p2p.broadcast_tx(txid, tx)

    return {"status": ok, "motivo": None if ok else motivo}


@app.post("/api/v1/mint")
def usuario_envia_tx(payload: dict, request: Request):
    return _tratar_tx(payload, request, de_usuario=True)


@app.get("/api/v1/mint_status/{txid}")
def mint_status(txid: str, request: Request):
    if not check_rate_limit("/api/v1/mint_status", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    if len(txid) != 64 or any(c not in "0123456789abcdef" for c in txid):
        return JSONResponse(status_code=404, content={"error": "not found"})
    with _resultados_cond:
        res = _resultados.get(txid)
    if res is not None:
        if res["ok"]:
            return {"estado": "confirmado", "altura": res["altura"]}
        return {"estado": "recusado", "motivo": res["motivo"] or "recusada_na_montagem"}
    if mempool.exists(txid):
        return {"estado": "pendente"}
    return {"estado": "desconhecido"}


@app.post("/api/v1/p2p/tx")
def p2p_tx(payload: dict, request: Request):
    return _tratar_tx(payload, request, de_usuario=False)


@app.get("/p2p/block/{h}")
def p2p_block_por_hash(h: str, request: Request):
    if not check_rate_limit("/p2p/block/get", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
        return JSONResponse(status_code=404, content={"error": "not found"})
    raw = chain.bloco_por_hash(h)
    if raw is None or raw.get("pruned") is True:
        return JSONResponse(status_code=404, content={"error": "not found"})
    return raw


@app.get("/p2p/blocks/ancestrais/{h}")
def p2p_blocos_ancestrais(h: str, request: Request, n: int = Query(64)):
    if not check_rate_limit("/p2p/block/get", request.client.host):
        return JSONResponse(status_code=429, content={"error": "rate limited"})
    if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
        return JSONResponse(status_code=404, content={"error": "not found"})
    n = max(1, min(int(n), 64))
    saida, bytes_, atual = [], 0, h
    while len(saida) < n and isinstance(atual, str):
        raw = chain.bloco_por_hash(atual)
        if raw is None or raw.get("pruned") is True:
            break
        bytes_ += len(json.dumps(raw))
        if saida and bytes_ > 3 * 1024 * 1024:
            break
        saida.append(raw)
        if raw.get("height", 0) == 0:
            break
        atual = raw.get("prev_hash")
    if not saida:
        return JSONResponse(status_code=404, content={"error": "not found"})
    return {"blocks": saida}


@app.post("/p2p/block")
def p2p_block_receive(payload: dict, request: Request):
    ip = request.client.host

    if not check_rate_limit("/p2p/block", ip):
        return JSONResponse(status_code=429, content={"error": "rate limited"})

    ok, msg = p2p.receive_block(payload, peer="ip:" + str(ip))

    if not ok:
        if msg == MSG_BLOCO_ORFAO:
            return JSONResponse(status_code=202, content={"status": "orphan_stored"})
        return JSONResponse(status_code=400, content={"error": msg})

    return {"status": "ok"}
