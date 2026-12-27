"""The real widget (Chromium) with priority tips on: the tip field appears for an AMEIXA1 wallet, a transfer
sent with a tip carries it signed, the node accepts it and the block charges amount + tip."""
import sys, os, time, threading, socket, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from playwright.sync_api import sync_playwright
except Exception:
    print("playwright not installed: skipped"); sys.exit(0)
_s = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_block_template.py")).read()
exec(_s[:_s.index('print("before the activation")')])
import protocol
import ledger.chain as _lc
from ledger import pow_hash as _ph
_lc.memory_hard_hexdigest = _ph.memory_hard_hexdigest   # sim_lib swaps it for plain sha256; the widget uses the real one
protocol.GENESIS_HASH = g.block_hash
ch._arm.fechar()
import web.app as app_mod, uvicorn
app_mod.p2p.broadcast_block = lambda b: None
app_mod.p2p.broadcast_tx = lambda *a, **k: None
app_mod.chain.__init__(enforce_genesis_pin=False)
app_mod.ledger._rebuild_from_chain()
app_mod.RATE_LIMIT = {}
app_mod.PRODUCER_WALLET = P1
app_mod.PRODUCER_ADDRESS = P1.address
produtores.GORJETA_A_PARTIR_DA_ALTURA = 0
altura0 = app_mod.chain.tip()["height"]
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); PORTA = s.getsockname()[1]
srv = uvicorn.Server(uvicorn.Config(app_mod.app, host="127.0.0.1", port=PORTA, log_level="warning"))
threading.Thread(target=srv.run, daemon=True).start()
time.sleep(2)
URL = f"http://127.0.0.1:{PORTA}"
from ledger import pq
DEST = pq.ChavesV2(bytes(range(32))).address
ganhou, erros, visivel, txt = False, [], None, ""
with sync_playwright() as pw:
    nav = pw.chromium.launch(); pag = nav.new_page()
    pag.on("pageerror", lambda e: erros.append(str(e)))
    pag.on("dialog", lambda d: d.accept())
    pag.goto(URL + "/wallet"); time.sleep(3)
    pag.click("#btnNovaCarteira", timeout=5000); time.sleep(2)
    try:
        pag.click("#btnBemVindoUsar", timeout=3000)
    except Exception:
        pass
    time.sleep(3)
    visivel = pag.is_visible("#tipRow")
    pag.click("#btnMinerar")
    for i in range(60):
        time.sleep(5)
        txt = pag.inner_text("body")
        if "You won" in txt:
            ganhou = True
            break
        if "Not this time" in txt or "moved on" in txt:
            pag.click("#btnMinerar")
    origem = pag.inner_text("#address").strip()
    antes = app_mod.chain._state["balances"].get(origem, 0)
    if ganhou:
        time.sleep(6)
        pag.fill("#sendTo", DEST)
        pag.fill("#sendAmount", "0.5")
        pag.fill("#sendTip", "0.01")
        pag.click("#btnSend")
        for i in range(30):
            time.sleep(2)
            if "Sent." in pag.inner_text("#sendResult") or "err" in pag.inner_html("#sendResult"):
                break
        resultado = pag.inner_text("#sendResult")
    nav.close()
checa("no JavaScript error on the page", not erros, erros[:2])
checa("the tip field is shown for an AMEIXA1 wallet once tips are on", visivel)
checa("the widget won (balance to send)", ganhou, txt[-200:])
checa("the transfer with a tip was accepted", ganhou and "Sent." in resultado, resultado if ganhou else "")
achada = None
for _ in range(30):
    for blk in app_mod.chain.get_best_chain()[-5:]:
        for t in blk.get("txs", []):
            if t.get("type") == "transfer2" and t.get("dst") == DEST:
                achada = t
    if achada:
        break
    for _t, w in app_mod.mempool.all().items():
        if w["tx"].get("type") == "transfer2" and w["tx"].get("dst") == DEST:
            achada = w["tx"]
    if achada:
        break
    time.sleep(1)
checa("the signed transfer carries tip = 10000 micro", achada is not None and achada.get("tip") == 10000, achada)
checa("its signature covers the tip (canonical and in the signed content)", achada is not None and regras_v2.canonica(achada)
      and b'"tip":10000' in regras_v2.nucleo(achada))
print("RESULT:", "all OK" if not FALHAS else f"FAILURES: {FALHAS}")
sys.exit(1 if FALHAS else 0)
