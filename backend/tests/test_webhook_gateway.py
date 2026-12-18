import asyncio

import httpx

from app.demo import webhook_gateway


def _call(method, path, monkeypatch, upstream_status=200):
    seen = {}

    async def fake_post(self, url, content=None, headers=None):
        seen.update(url=url, content=content, headers=headers)
        return httpx.Response(upstream_status, json={"status": "ok"})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    async def run():
        transport = httpx.ASGITransport(app=webhook_gateway.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://gw") as client:
            return await client.request(
                method,
                path,
                content=b'{"a":1}',
                headers={"X-Hub-Signature-256": "sha256=abc", "Authorization": "Bearer secret", "Cookie": "x=1"},
            )

    return asyncio.run(run()), seen


def test_only_webhook_posts_are_forwarded(monkeypatch):
    response, seen = _call("POST", "/api/integrations/github", monkeypatch)
    assert response.status_code == 200
    assert seen["url"].endswith("/api/integrations/github")
    assert seen["content"] == b'{"a":1}'
    assert seen["headers"]["x-hub-signature-256"] == "sha256=abc"
    assert "authorization" not in seen["headers"] and "cookie" not in seen["headers"]

    for method, path in [("GET", "/api/integrations/github"), ("POST", "/api/auth/login"), ("GET", "/docs")]:
        response, seen = _call(method, path, monkeypatch)
        assert response.status_code == 404
        assert seen == {}
