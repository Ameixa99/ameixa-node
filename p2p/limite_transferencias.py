"""Node policy (not consensus): rate limit for transfers entering this node's
mempool, overall and per address.
"""

import collections
import threading
import time

# Node policy limits.
POR_ENDERECO_MAX = 6
POR_ENDERECO_JANELA_S = 60.0
SUSTENTADO_MAX = 300
SUSTENTADO_JANELA_S = 60.0
RESERVA_NOVOS = 100
ORIGENS_MAX = 20_000

MOTIVO_ENDERECO = "limite_por_endereco"
MOTIVO_SUSTENTADO = "limite_sustentado"


class LimiteTransferencias:
    def __init__(self, por_endereco=POR_ENDERECO_MAX, janela_endereco=POR_ENDERECO_JANELA_S,
                 sustentado=SUSTENTADO_MAX, janela_sustentado=SUSTENTADO_JANELA_S,
                 origens_max=ORIGENS_MAX, relogio=time.time, reserva_novos=RESERVA_NOVOS):
        self.por_endereco = por_endereco
        self.janela_endereco = float(janela_endereco)
        self.sustentado = sustentado
        self.janela_sustentado = float(janela_sustentado)
        self.origens_max = origens_max
        self.reserva_novos = reserva_novos
        self._relogio = relogio
        self._trava = threading.Lock()
        self._por_origem = {}
        self._geral = collections.deque()

    @staticmethod
    def _podar(fila, corte):
        while fila and fila[0] <= corte:
            fila.popleft()

    def conferir(self, src):
        agora = self._relogio()
        with self._trava:
            ativo = False
            if self.por_endereco is not None and isinstance(src, str):
                fila = self._por_origem.get(src)
                if fila is not None:
                    self._podar(fila, agora - self.janela_endereco)
                    if not fila:
                        del self._por_origem[src]
                    else:
                        ativo = True
            if self.sustentado is not None:
                self._podar(self._geral, agora - self.janela_sustentado)
                teto = self.sustentado
                if ativo and self.reserva_novos:
                    teto = self.sustentado - min(self.reserva_novos, self.sustentado // 3)
                if len(self._geral) >= teto:
                    return MOTIVO_SUSTENTADO
            if ativo and self.por_endereco is not None and len(self._por_origem[src]) >= self.por_endereco:
                return MOTIVO_ENDERECO
        return None

    def registrar(self, src):
        agora = self._relogio()
        with self._trava:
            if self.sustentado is not None:
                self._podar(self._geral, agora - self.janela_sustentado)
                self._geral.append(agora)
            if self.por_endereco is not None and isinstance(src, str):
                fila = self._por_origem.get(src)
                if fila is None:
                    if len(self._por_origem) >= self.origens_max:
                        self._limpar(agora)
                    fila = self._por_origem[src] = collections.deque()
                self._podar(fila, agora - self.janela_endereco)
                fila.append(agora)

    def _limpar(self, agora):
        corte = agora - self.janela_endereco
        for k in [k for k, f in self._por_origem.items() if not f or f[-1] <= corte]:
            del self._por_origem[k]
        sobra = len(self._por_origem) - self.origens_max + max(1, self.origens_max // 10)
        if sobra > 0:
            for k, _ in sorted(self._por_origem.items(), key=lambda kv: kv[1][-1])[:sobra]:
                del self._por_origem[k]

    def estado(self):
        agora = self._relogio()
        with self._trava:
            self._podar(self._geral, agora - self.janela_sustentado)
            return {"aceitas_na_janela": len(self._geral), "origens": len(self._por_origem)}
