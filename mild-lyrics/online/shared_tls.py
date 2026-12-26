"""One TLS context for every plain urllib / http.client HTTPS connection.

http.client builds a fresh ssl context for each HTTPS connection that was not handed
one (urllib.request.urlopen does not hand one), and on Windows a fresh context loads and
parses the whole Windows certificate store: 17-19 ms each, with the GIL held. A song
change fires dozens of requests, so the drawing thread lost whole frames to it -- py-spy
over ten quick skips (2026-12-08): 44% of the samples holding the GIL were in
ssl._load_windows_store_certs, all from urllib's HTTPSConnection, and the frame rate
fell to ~20.

install() makes ssl._create_default_https_context (what http.client calls) return one
context, built once. The same checks as the default: CERT_REQUIRED, hostname checked,
the system's trusted roots. A context is safe to share between threads for making
connections; the only things http.client sets on it per connection are ALPN
"http/1.1" and post-handshake auth, set here once, and a repeat of the same ALPN is
ignored so no thread changes the context under another's handshake. Code that passes
its own context (or calls ssl.create_default_context itself) is unchanged.
"""

from __future__ import annotations

import ssl
import threading

_lock = threading.Lock()
_ctx = None
_ALPN = ["http/1.1"]


class _Shared(ssl.SSLContext):
    def set_alpn_protocols(self, protocols) -> None:
        if list(protocols) == _ALPN:
            return                                       # set once, at the start

        super().set_alpn_protocols(protocols)


def context() -> ssl.SSLContext:
    """The shared client context, made the first time it is asked for."""
    global _ctx
    if _ctx is None:
        with _lock:
            if _ctx is None:
                ctx = _Shared(ssl.PROTOCOL_TLS_CLIENT)  # CERT_REQUIRED, check_hostname

                ctx.load_default_certs(ssl.Purpose.SERVER_AUTH)
                ssl.SSLContext.set_alpn_protocols(ctx, _ALPN)
                if ctx.post_handshake_auth is not None:
                    ctx.post_handshake_auth = True

                _ctx = ctx

    return _ctx


def install() -> None:
    """Every HTTPS connection made without a context of its own shares context()."""
    ssl._create_default_https_context = context
