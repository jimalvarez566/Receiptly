"""Client-address key for the slowapi rate limits.

Behind a proxy or tunnel (for example a Cloudflare tunnel, which adds the
client address to X-Forwarded-For), every request arrives from the proxy's
address, so keying on the TCP peer would make all users share one limit.
The proxy appends the address it saw to X-Forwarded-For. A client can put
anything on the LEFT of that header but cannot control what the proxy
appends, so we key on the RIGHTMOST non-empty entry — not the leftmost,
which is spoofable. Without the header (direct local access) we fall back to
the peer address.

This function reads the header itself, so it does not depend on uvicorn's
--proxy-headers / --forwarded-allow-ips setting.

If more than one proxy hop sits in front of the app, the rightmost entry may
be an internal address and the limit becomes shared across users (still not
spoofable).
"""
from slowapi.util import get_remote_address
from starlette.requests import Request


def client_ip(request: Request) -> str:
    header = request.headers.get("x-forwarded-for", "")
    entries = [part.strip() for part in header.split(",") if part.strip()]
    if entries:
        return entries[-1]
    return get_remote_address(request)
