"""Frontend files are served with Cache-Control: no-cache, so browsers revalidate
(ETag / Last-Modified) and pick up new ES modules after a release.

Calls the StaticFiles app directly with a minimal ASGI scope (httpx is not installed,
so FastAPI's TestClient is not used). Uses a temporary directory, not frontend/.
"""
import asyncio

from backend.api.main import RevalidatingStaticFiles


def _get(app, path: str, headers: list[tuple[bytes, bytes]] | None = None) -> tuple[int, dict]:
    scope = {
        "type": "http", "http_version": "1.1", "method": "GET", "scheme": "http",
        "path": path, "raw_path": path.encode(), "root_path": "", "query_string": b"",
        "headers": headers or [], "server": ("testserver", 80), "client": ("testclient", 1),
    }
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    return start["status"], {k.decode().lower(): v.decode() for k, v in start["headers"]}


def _site(tmp_path):
    (tmp_path / "js").mkdir()
    (tmp_path / "js" / "details.js").write_text("export const x = 1;\n", encoding="utf-8")
    (tmp_path / "index.html").write_text("<!doctype html><title>t</title>\n", encoding="utf-8")
    return RevalidatingStaticFiles(directory=tmp_path, html=True)


def test_js_module_is_served_with_no_cache(tmp_path):
    status, headers = _get(_site(tmp_path), "/js/details.js")
    assert status == 200
    assert headers["cache-control"] == "no-cache"
    assert headers.get("etag")  # revalidation stays cheap


def test_index_page_is_served_with_no_cache(tmp_path):
    status, headers = _get(_site(tmp_path), "/")
    assert status == 200
    assert headers["cache-control"] == "no-cache"


def test_unchanged_file_still_answers_304(tmp_path):
    app = _site(tmp_path)
    _, first = _get(app, "/js/details.js")
    status, headers = _get(app, "/js/details.js", [(b"if-none-match", first["etag"].encode())])
    assert status == 304
    assert headers["cache-control"] == "no-cache"
