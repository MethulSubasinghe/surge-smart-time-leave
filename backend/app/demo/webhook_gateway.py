"""Webhook-only gateway for testing live GitHub/Jira deliveries through a public tunnel.

Run it next to the backend and point the tunnel at it, so only the two signed
webhook endpoints are reachable from the internet; login and the rest of the API
stay on localhost:

    uvicorn app.demo.webhook_gateway:app --host 127.0.0.1 --port 8100
    cloudflared tunnel --url http://127.0.0.1:8100
"""

import os

import httpx

BACKEND = os.environ.get("GATEWAY_BACKEND_URL", "http://127.0.0.1:8000")
ALLOWED = {"/api/integrations/github", "/api/integrations/jira"}
FORWARD_HEADERS = {
    "content-type",
    "user-agent",
    "x-github-event",
    "x-github-delivery",
    "x-hub-signature-256",
    "x-hub-signature",
    "x-atlassian-webhook-identifier",
}
MAX_BODY = 25 * 1024 * 1024  # same cap as the nginx config in production


async def _reply(send, status: int, body: bytes = b"", content_type: bytes = b"text/plain") -> None:
    await send({"type": "http.response.start", "status": status, "headers": [(b"content-type", content_type)]})
    await send({"type": "http.response.body", "body": body})


async def app(scope, receive, send):
    if scope["type"] != "http":
        return
    if scope["method"] != "POST" or scope["path"] not in ALLOWED:
        await _reply(send, 404, b"Not found")
        return
    body = b""
    while True:
        message = await receive()
        body += message.get("body", b"")
        if len(body) > MAX_BODY:
            await _reply(send, 413, b"Payload too large")
            return
        if not message.get("more_body"):
            break
    headers = {k.decode(): v.decode() for k, v in scope["headers"] if k.decode().lower() in FORWARD_HEADERS}
    async with httpx.AsyncClient(timeout=30) as client:
        upstream = await client.post(BACKEND + scope["path"], content=body, headers=headers)
    await _reply(send, upstream.status_code, upstream.content, upstream.headers.get("content-type", "application/json").encode())
