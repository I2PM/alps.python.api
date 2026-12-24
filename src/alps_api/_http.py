"""One HTTP request with the standard library, without the automatisms of ``urllib.request.urlopen``: no cookies, no
logins but the given one, redirects only where they are safe, and a limit for the whole request."""

from __future__ import annotations

import contextlib
import functools
import http.client
import re
import socket
import ssl
import string
import threading
import time
import urllib.request
from collections.abc import Mapping
from email.message import Message
from typing import NamedTuple
from urllib.parse import quote, urljoin, urlsplit

CONNECT_TIMEOUT = 20.0
"""Seconds to connect."""
TIMEOUT = 60.0
"""Seconds for everything: connecting, sending, redirects, and the whole answer."""
_MAX_REDIRECTS = 5

# As java.net.URI: a host name or address, and only characters an address may contain (non-ASCII ones are sent
# percent-encoded)
_OTHER = "\u00a1-\u1fff\u2010-\u2027\u2030-\u205e\u2070-\u2fff\u3001-\ud7ff\uf900-\U0010ffff"
_PATH = rf"(?:[A-Za-z0-9\-._~!$&'()*+,;=:@/{_OTHER}]|%[0-9A-Fa-f]{{2}})"
_ADDRESS = re.compile(
    r"https?://(?:[A-Za-z0-9](?:[A-Za-z0-9.\-]*[A-Za-z0-9])?\.?|\[[0-9A-Fa-f:.]+\])(?::(?P<port>[0-9]{0,5}))?"
    rf"(?:/{_PATH}*)?(?:\?(?:{_PATH}|[?\[\]])*)?", re.IGNORECASE)


class Response(NamedTuple):
    status: int
    headers: Message
    body: bytes


def is_address(text: str) -> bool:
    """Whether a text is a valid http(s) address without user name, password and fragment."""
    match = _ADDRESS.fullmatch(text)
    return match is not None and int(match["port"] or 0) <= 65535


def is_this_computer(address: str) -> bool:
    """Whether an address is on this computer, by its host's name or literal address; names are not looked up."""
    host = (urlsplit(address).hostname or "").lower()
    return (host == "localhost" or host.endswith(".localhost") or host == "::1"
            or re.fullmatch(r"127\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", host) is not None)


def send(method: str, address: str, headers: Mapping[str, str], body: bytes | None = None, *,
         follow_redirects: bool = False) -> Response:
    """The server's answer, whatever its status. Raises OSError if there is none.

    Redirects are followed for GET only, and never from https to http; one that is not followed is the answer."""
    try:
        with _Deadline(TIMEOUT) as deadline:
            target = address
            for _ in range(_MAX_REDIRECTS + 1):
                response = _send(method, target, headers, body, deadline)
                following = _redirect(target, response) if follow_redirects and method == "GET" else None
                if following is None:
                    break
                target = following
            return response
    except (OSError, http.client.HTTPException) as e:
        reason = getattr(e, "reason", None) or e  # URLError wraps the actual error
        raise OSError(f"No answer from {address}: {str(reason) or type(reason).__name__}") from e


def _send(method: str, address: str, headers: Mapping[str, str], body: bytes | None,
          deadline: _Deadline) -> Response:
    parts = urlsplit(address)
    url = quote(parts._replace(path=parts.path or "/").geturl(), safe=string.punctuation)
    # Only these handlers: urllib's default ones would also follow redirects, with the Authorization header.
    # The system's proxies are used, but not for this computer: a login must not leave it.
    opener = urllib.request.OpenerDirector()
    opener.addheaders = [("User-Agent", "alps-python-api")]
    opener.add_handler(urllib.request.ProxyHandler({} if is_this_computer(address) else None))
    opener.add_handler(_Handler(deadline))
    # no compressed answers: they can have another ETag, with which If-Match would fail
    request = urllib.request.Request(url, data=body, headers={**headers, "Accept-Encoding": "identity"}, method=method)
    with opener.open(request, timeout=CONNECT_TIMEOUT) as response:
        content = response.read()
        deadline.check()  # a connection closed by the deadline can look like the end of the answer
        return Response(response.status, response.headers, content)


def _redirect(address: str, response: Response) -> str | None:
    """Where a redirect leads, or None if it is none or must not be followed."""
    location = response.headers.get("Location")
    if response.status not in (301, 302, 303, 307, 308) or not location:
        return None
    try:
        # http.client decodes headers as Latin-1; quoting restores the bytes the server sent
        target = urljoin(address, quote(location, safe=string.punctuation, encoding="iso-8859-1")).split("#", 1)[0]
    except ValueError:
        return None
    downgrade = address.lower().startswith("https:") and not target.lower().startswith("https:")
    return target if is_address(target) and not downgrade else None


class _Deadline:
    """Ends a request that takes too long altogether. A socket's timeout is not enough: it starts again with every
    byte that arrives."""

    def __init__(self, seconds: float):
        self._seconds = seconds
        self._end = time.monotonic() + seconds
        self._socket: socket.socket | None = None
        self._timer = threading.Timer(seconds, self._expire)
        self._timer.daemon = True

    def __enter__(self) -> _Deadline:
        self._timer.start()
        return self

    def __exit__(self, kind: type | None, error: BaseException | None, traceback: object) -> None:
        self._timer.cancel()
        if isinstance(error, (OSError, http.client.HTTPException)):
            self.check()

    def check(self) -> None:
        if time.monotonic() >= self._end:
            raise TimeoutError(f"no complete answer within {self._seconds:g} seconds")

    def watch(self, sock: socket.socket) -> None:
        self._socket = sock
        self.check()
        sock.settimeout(self._seconds)

    def _expire(self) -> None:
        sock = self._socket
        if sock is not None:
            with contextlib.suppress(OSError):  # closed already
                # not SSLSocket.shutdown: it changes the state the reading thread works with
                socket.socket.shutdown(sock, socket.SHUT_RDWR)


class _Handler(urllib.request.AbstractHTTPHandler):
    """Opens http and https addresses with connections that a deadline watches."""

    def __init__(self, deadline: _Deadline):
        super().__init__()
        self._deadline = deadline

    http_request = https_request = urllib.request.AbstractHTTPHandler.do_request_

    def http_open(self, request: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(self._watched(http.client.HTTPConnection), request)

    def https_open(self, request: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(self._watched(http.client.HTTPSConnection), request, context=_tls())

    def _watched(self, kind: type[http.client.HTTPConnection]) -> type[http.client.HTTPConnection]:
        deadline = self._deadline

        class Connection(kind):  # type: ignore[misc, valid-type]
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self._create_connection = _connect

            def connect(self) -> None:
                super().connect()
                deadline.watch(self.sock)

        return Connection


@functools.lru_cache(maxsize=1)
def _tls() -> ssl.SSLContext:
    context = ssl.create_default_context()  # checks certificates and host names
    context.set_alpn_protocols(["http/1.1"])
    return context


def _connect(address: tuple[str, int], timeout: float, source_address: object = None) -> socket.socket:
    """As ``socket.create_connection``, but trying IPv4 first, as Java does, and with one timeout for all of a host's
    addresses. Many local servers listen on IPv4 only, and Windows takes two seconds to find that out for ``::1``."""
    host, port = address
    end = time.monotonic() + timeout
    error: OSError | None = None
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for family, kind, protocol, _, target in sorted(found, key=lambda a: a[0] != socket.AF_INET):
        remaining = end - time.monotonic()
        if remaining <= 0:
            break
        try:
            sock = socket.socket(family, kind, protocol)
        except OSError as e:  # for example no IPv6
            error = error or e
            continue
        try:
            sock.settimeout(remaining)
            sock.connect(target)
            sock.settimeout(timeout)  # for a TLS handshake
            return sock
        except OSError as e:
            sock.close()
            error = error or e
    raise error or TimeoutError("timed out")
