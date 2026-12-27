"""The real widget (Chromium) against a real node with the block template on: a new wallet mines, the win
carries the template fields, the signature checks and the template block is built with it weighing."""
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
altura0 = app_mod.chain.tip()["height"]
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); PORTA = s.getsockname()[1]
srv = uvicorn.Server(uvicorn.Config(app_mod.app, host="127.0.0.1", port=PORTA, log_level="warning"))
threading.Thread(target=srv.run, daemon=True).start()
time.sleep(2)
URL = f"http://127.0.0.1:{PORTA}"
ganhou, erros = False, []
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
    time.sleep(2)
    pag.click("#btnMinerar")
    txt = ""
    for i in range(60):
        time.sleep(5)
        txt = pag.inner_text("body")
        if "You won" in txt:
            ganhou = True
            break
        if "Not this time" in txt or "moved on" in txt:
            pag.click("#btnMinerar")
    nav.close()
checa("no JavaScript error on the page", not erros, erros[:2])
checa("the widget won and the win was confirmed in a block", ganhou and "confirmed in block" in txt, txt[-300:])
cad = app_mod.chain.get_best_chain()
blk = cad[-1]
vit = [t for t in blk.get("txs", []) if t.get("type") == "mint2"]
checa("the block is a template block and the win carries its fields",
      produtores.molde(blk["height"]) and vit and all(t.get("template_height") == blk["height"] for t in vit))
checa("the win weighs in the block (weight 1 + W)", vit and molde.peso_novo(blk) == 1 + blk["weight_unit"] * len(molde.vitorias_que_pesam(blk)) and molde.vitorias_que_pesam(blk), (len(vit), molde.peso_novo(blk)))
print("RESULT:", "all OK" if not FALHAS else f"FAILURES: {FALHAS}")
sys.exit(1 if FALHAS else 0)
