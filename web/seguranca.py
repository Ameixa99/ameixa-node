"""Security headers for every response and the content security policy of the pages."""

import base64
import hashlib
import re

_SCRIPT_INLINE = re.compile(r"<script(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script\s*>", re.S | re.I)

HSTS_SEGUNDOS = 7 * 24 * 3600

FIXOS = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"geolocation=(), camera=(), microphone=(), payment=(), usb=()"),
    (b"strict-transport-security", ("max-age=%d" % HSTS_SEGUNDOS).encode()),
)


def hashes_de_scripts_inline(html):
    if isinstance(html, bytes):
        html = html.decode("utf-8", "replace")
    saida = set()
    for m in _SCRIPT_INLINE.finditer(html):
        texto = m.group(1)
        if texto.strip() == "":
            continue
        saida.add("'sha256-%s'" % base64.b64encode(hashlib.sha256(texto.encode("utf-8")).digest()).decode())
    return sorted(saida)


def csp(html, embutivel=False):
    scripts = " ".join(["'self'"] + hashes_de_scripts_inline(html))
    partes = [
        "default-src 'none'",
        "script-src " + scripts,
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "font-src 'self'",
        "manifest-src 'self'",
        "base-uri 'none'",
        "form-action 'self'",
        "object-src 'none'",
        "frame-ancestors " + ("*" if embutivel else "'none'"),
    ]
    return "; ".join(partes)


class CabecalhosDeSeguranca:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def enviar(msg):
            if msg["type"] == "http.response.start":
                existentes = {k.lower() for k, _ in msg.get("headers", [])}
                extras = [(k, v) for k, v in FIXOS if k not in existentes]
                ctype = b""
                for k, v in msg.get("headers", []):
                    if k.lower() == b"content-type":
                        ctype = v.lower()
                if ctype.startswith(b"text/html") and b"x-frame-options" not in existentes \
                        and b"content-security-policy" in existentes:
                    for k, v in msg.get("headers", []):
                        if k.lower() == b"content-security-policy" and b"frame-ancestors 'none'" in v:
                            extras.append((b"x-frame-options", b"DENY"))
                msg = dict(msg)
                msg["headers"] = list(msg.get("headers", [])) + extras
            await send(msg)

        await self.app(scope, receive, enviar)
