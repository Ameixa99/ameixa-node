"""Protection for outgoing HTTP requests to addresses supplied by peers
(private and reserved addresses, size and time limits).
"""

import ipaddress
import json
import socket
import threading
import time
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool


MAX_RESP_BYTES_PEQUENA = 64 * 1024
MAX_RESP_BYTES_BLOCO = 1024 * 1024 + 64 * 1024
MAX_RESP_BYTES_SNAPSHOT = 50 * 1024 * 1024
MAX_RESP_BYTES_LOTE = 8 * 1024 * 1024


class RespostaDeTamanhoExcedido(Exception):
    pass


class _RespostaLimitada:
    def __init__(self, status_code, conteudo_bytes):
        self.status_code = status_code
        self._conteudo = conteudo_bytes

    @property
    def text(self):
        return self._conteudo.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self._conteudo)


def ip_publico(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if ip.version == 6:
        if any(ip in faixa for faixa in _IPV6_NUNCA_PUBLICO):
            return False
        mapeado = ip.ipv4_mapped
        if mapeado is not None:
            ip = mapeado
        elif ip.sixtofour is not None:
            ip = ip.sixtofour
        elif ip.teredo is not None:
            return False
        elif ip in _NAT64_PADRAO:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip.is_global and not ip.is_multicast


_IPV6_NUNCA_PUBLICO = tuple(ipaddress.ip_network(f) for f in (
    "::/96",
    "::ffff:0:0:0/96",
    "64:ff9b:1::/48",
    "fec0::/10",
    "5f00::/16",
    "3fff::/20",
))
_NAT64_PADRAO = ipaddress.ip_network("64:ff9b::/96")


PRAZO_DNS_S = 5


MAX_DNS_EM_ANDAMENTO = 16
_DNS_VAGAS = threading.BoundedSemaphore(MAX_DNS_EM_ANDAMENTO)
# Names announced by other nodes resolve in a separate group, so slow announced names cannot take
# the slots used by this node's own connections.
MAX_DNS_ANUNCIOS = 4
_DNS_VAGAS_ANUNCIOS = threading.BoundedSemaphore(MAX_DNS_ANUNCIOS)


def getaddrinfo_com_prazo(host, port, *args, prazo=None, anuncio=False):
    """socket.getaddrinfo with one total deadline (waiting for a slot plus the lookup)."""
    prazo = PRAZO_DNS_S if prazo is None else prazo
    fim = time.monotonic() + prazo
    vagas = _DNS_VAGAS_ANUNCIOS if anuncio else _DNS_VAGAS
    saida = {}
    if not vagas.acquire(timeout=prazo):
        raise socket.gaierror(socket.EAI_AGAIN, f"too many name lookups in progress ({host})")

    def _rodar():
        try:
            saida["infos"] = socket.getaddrinfo(host, port, *args)
        except BaseException as e:  # noqa: BLE001
            saida["erro"] = e
        finally:
            vagas.release()

    t = threading.Thread(target=_rodar, daemon=True)
    try:
        t.start()
    except BaseException:
        vagas.release()
        raise
    t.join(max(0.0, fim - time.monotonic()))
    if t.is_alive():
        raise socket.gaierror(socket.EAI_AGAIN, f"DNS lookup of {host} exceeded {prazo}s")
    if "erro" in saida:
        raise saida["erro"]
    return saida["infos"]

def conectar_publico(host, port, timeout, source_address=None, socket_options=None):
    if isinstance(host, str) and host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    ultimo_erro = None
    for af, tipo, proto, _canon, sa in getaddrinfo_com_prazo(host, port, 0, socket.SOCK_STREAM):
        if not ip_publico(sa[0]):
            ultimo_erro = OSError(f"non-public destination blocked: {sa[0]}")
            continue
        sock = None
        try:
            sock = socket.socket(af, tipo, proto)
            _guarda = getattr(_LOCAL_GUARDA, "atual", None)
            if _guarda is not None:
                _guarda.registrar(sock)
            for opt in (socket_options or ()):
                sock.setsockopt(*opt)
            if timeout is not None and timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sa)
            return sock
        except OSError as e:
            ultimo_erro = e
            if sock is not None:
                sock.close()
    raise ultimo_erro or OSError("no public address for " + str(host))


def _nova_conexao_segura(self):
    return conectar_publico(
        getattr(self, "_dns_host", self.host), self.port, self.timeout,
        source_address=self.source_address, socket_options=self.socket_options)


class _ConexaoHTTPSegura(HTTPConnection):
    _new_conn = _nova_conexao_segura


class _ConexaoHTTPSSegura(HTTPSConnection):
    _new_conn = _nova_conexao_segura


class _ReusoNoPrazo:
    """A connection reused from the pool (keep-alive) also falls under the total deadline of the
    current call."""

    def _get_conn(self, timeout=None):
        conn = super()._get_conn(timeout)
        sock = getattr(conn, "sock", None)
        guarda = getattr(_LOCAL_GUARDA, "atual", None)
        if sock is not None and guarda is not None:
            guarda.registrar(sock)
        return conn


class _PoolHTTPSeguro(_ReusoNoPrazo, HTTPConnectionPool):
    ConnectionCls = _ConexaoHTTPSegura


class _PoolHTTPSSeguro(_ReusoNoPrazo, HTTPSConnectionPool):
    ConnectionCls = _ConexaoHTTPSSegura


class _AdaptadorSeguro(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": _PoolHTTPSeguro, "https": _PoolHTTPSSeguro}


_LOCAL = threading.local()
_LOCAL_GUARDA = threading.local()


class _Guarda:
    def __init__(self, prazo):
        self.prazo = prazo
        self.inicio = time.monotonic()
        self.estourou = threading.Event()
        self._socks = []
        self._lock = threading.Lock()
        self._relogio = threading.Timer(prazo, self._cortar)
        self._relogio.daemon = True

    def iniciar(self):
        _LOCAL_GUARDA.atual = self
        self._relogio.start()

    def registrar(self, sock):
        with self._lock:
            self._socks.append(sock)
        if self.estourou.is_set():
            self._derrubar(sock)

    @staticmethod
    def _derrubar(sock):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass

    def _cortar(self):
        self.estourou.set()
        with self._lock:
            socks = list(self._socks)
        for sk in socks:
            self._derrubar(sk)

    def restante(self):
        return max(0.1, self.prazo - (time.monotonic() - self.inicio))

    def encerrar(self):
        self._relogio.cancel()
        if getattr(_LOCAL_GUARDA, "atual", None) is self:
            _LOCAL_GUARDA.atual = None


def _sessao():
    s = getattr(_LOCAL, "sessao", None)
    if s is None:
        s = requests.Session()
        s.trust_env = False
        ad = _AdaptadorSeguro(pool_connections=4, pool_maxsize=4)
        s.mount("http://", ad)
        s.mount("https://", ad)
        _LOCAL.sessao = s
    return s


PRAZO_TOTAL_PADRAO_S = 30


class PrazoTotalExcedido(Exception):
    """The response took longer than the total time limit, even while arriving bit by bit."""


def _armar_prazo(r, prazo):
    estourou = threading.Event()

    def _cortar():
        estourou.set()
        for achar in (lambda: r.raw._connection.sock, lambda: r.raw._fp.fp.raw._sock):
            try:
                sk = achar()
                if sk is not None:
                    sk.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
        try:
            r.close()
        except Exception:
            pass

    relogio = threading.Timer(prazo, _cortar)
    relogio.daemon = True
    relogio.start()
    return estourou, relogio


def get_limitado(url, timeout, max_bytes, allow_redirects=False, prazo=None):
    if prazo is None:
        prazo = max(PRAZO_TOTAL_PADRAO_S, min(300, max_bytes / (200 * 1024)))
    guarda = _Guarda(prazo)
    guarda.iniciar()
    try:
        with _sessao().get(url, timeout=timeout, allow_redirects=allow_redirects, stream=True) as r:
            pedacos = []
            total = 0
            for pedaco in r.iter_content(chunk_size=8192):
                total += len(pedaco)
                if total > max_bytes:
                    raise RespostaDeTamanhoExcedido(
                        f"response from {url} exceeds the limit of {max_bytes} bytes"
                    )
                pedacos.append(pedaco)
            if guarda.estourou.is_set():
                raise PrazoTotalExcedido(f"response from {url} exceeded {prazo}s")
            return _RespostaLimitada(r.status_code, b"".join(pedacos))
    except (RespostaDeTamanhoExcedido, PrazoTotalExcedido):
        raise
    except Exception:
        if guarda.estourou.is_set():
            raise PrazoTotalExcedido(f"response from {url} exceeded {prazo}s")
        raise
    finally:
        guarda.encerrar()


def post_json_resposta(url, payload, timeout, max_bytes=2048, prazo=5):
    guarda = _Guarda(prazo)
    guarda.iniciar()
    try:
        with _sessao().post(url, json=payload, timeout=timeout, allow_redirects=False, stream=True) as r:
            corpo = b""
            for pedaco in r.iter_content(chunk_size=1024):
                corpo += pedaco
                if len(corpo) > max_bytes:
                    return r.status_code, None
            if guarda.estourou.is_set():
                raise PrazoTotalExcedido(f"response from {url} exceeded {prazo}s")
            try:
                dados = json.loads(corpo.decode("utf-8")) if corpo else None
            except ValueError:
                dados = None
            return r.status_code, dados if isinstance(dados, dict) else None
    except PrazoTotalExcedido:
        raise
    except Exception:
        if guarda.estourou.is_set():
            raise PrazoTotalExcedido(f"response from {url} exceeded {prazo}s")
        raise
    finally:
        guarda.encerrar()


def post_json_limitado(url, payload, timeout, prazo=10):
    guarda = _Guarda(prazo)
    guarda.iniciar()
    try:
        with _sessao().post(url, json=payload, timeout=timeout, allow_redirects=False, stream=True) as r:
            status = r.status_code
        if guarda.estourou.is_set():
            raise PrazoTotalExcedido(f"response from {url} exceeded {prazo}s")
        return status
    except PrazoTotalExcedido:
        raise
    except Exception:
        if guarda.estourou.is_set():
            raise PrazoTotalExcedido(f"response from {url} exceeded {prazo}s")
        raise
    finally:
        guarda.encerrar()


def _ip_is_perigoso(ip_str: str) -> bool:
    try:
        ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return not ip_publico(ip_str)


def url_peer_bem_formada(url) -> bool:
    try:
        if not isinstance(url, str) or not url or len(url) > 200 or any(c.isspace() for c in url):
            return False
        u = urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            return False
        if u.username or u.password or u.query or u.fragment or u.params:
            return False
        if u.path not in ("", "/"):
            return False
        if u.hostname == "localhost":
            return False
        try:
            ipaddress.ip_address(u.hostname)
        except ValueError:
            return True
        return ip_publico(u.hostname)
    except Exception:
        return False


def is_safe_peer_url(url: str, anuncio=False) -> bool:
    try:
        if not url_peer_bem_formada(url):
            return False

        host = urlparse(url).hostname

        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            pass

        try:
            infos = getaddrinfo_com_prazo(host, None, anuncio=anuncio)
        except socket.gaierror:
            return False

        for info in infos:
            if not ip_publico(info[4][0]):
                return False

        return True
    except Exception:
        return False


_PORTA_PADRAO = {"http": 80, "https": 443}


def url_peer_canonica(url):
    u = urlparse(url)
    esquema = u.scheme.lower()
    try:
        porta = u.port
    except ValueError:
        return f"{esquema}://{u.netloc.lower()}"
    host = (u.hostname or "").rstrip(".")
    if not host:
        return f"{esquema}://{u.netloc.lower()}"
    if ":" in host:
        host = f"[{host}]"
    if porta is not None and porta != _PORTA_PADRAO.get(esquema):
        host = f"{host}:{porta}"
    return f"{esquema}://{host}"


def ips_do_peer(url, anuncio=False):
    try:
        host = urlparse(url).hostname
        try:
            return frozenset({str(ipaddress.ip_address(host))})
        except ValueError:
            pass
        return frozenset(str(info[4][0]) for info in getaddrinfo_com_prazo(host, None, anuncio=anuncio))
    except Exception:
        return frozenset()


def rede_do_ip(ip_str):
    try:
        ip = ipaddress.ip_address(ip_str)
        return str(ipaddress.ip_network(f"{ip}/{24 if ip.version == 4 else 48}", strict=False))
    except ValueError:
        return None
