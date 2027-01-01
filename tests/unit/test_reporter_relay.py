import asyncio
import functools
import http.server
import re
import threading
from email.utils import formatdate

import httpx

from flow_sdk.core.webapp.presence import ESCAPE_MESSAGE
from flow_sdk.server.reporter_relay import REPORTER_PATH, inject, latest_load, relay_port


def _serve(folder):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(folder))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_inject_puts_script_first_in_head():
    out = inject(b"<html><head><title>x</title></head></html>")
    assert out.startswith(b'<html><head><script src="/__flowpad/reporter.js?load="></script><script>')
    assert b"__flowpadPresence" in out and out.endswith(b"</script><title>x</title></head></html>"), (
        "the reporter first, then the script that lists the page as a live connection, then the page's own head"
    )
    assert ESCAPE_MESSAGE.encode() in out, "Esc pressed in the page reaches the app showing it"


def test_inject_without_head_goes_on_top():
    assert inject(b"<p>hi</p>").startswith(b"<script")


async def test_relay_adds_reporter_to_html_and_passes_the_rest(tmp_path):
    (tmp_path / "index.html").write_text("<!doctype html><html><head></head><body>app</body></html>")
    (tmp_path / "main.js").write_text("console.log(1)")
    server = _serve(tmp_path)
    try:
        port = await relay_port(server.server_address[1])
        async with httpx.AsyncClient() as client:
            page = await client.get(f"http://127.0.0.1:{port}/")
            script = await client.get(f"http://127.0.0.1:{port}/main.js")
            reporter = await client.get(f"http://127.0.0.1:{port}{REPORTER_PATH}")
        assert page.status_code == 200 and REPORTER_PATH in page.text and "app" in page.text
        assert int(page.headers["content-length"]) == len(page.content)
        assert script.text == "console.log(1)"
        assert "flowpad:page-report" in reporter.text
        # the same upstream gets the same relay
        assert await relay_port(server.server_address[1]) == port
    finally:
        await asyncio.to_thread(server.shutdown)


def _load_id(page: httpx.Response) -> str:
    return re.search(r"reporter\.js\?load=([\w-]+)", page.text).group(1)


async def test_a_reload_is_a_new_document_and_other_files_are_still_cached(tmp_path):
    """A 304 would show the browser's copy, which names an older load: its errors would be taken for stale."""
    (tmp_path / "index.html").write_text("<html><head></head><body>app</body></html>")
    (tmp_path / "main.js").write_text("console.log(1)")
    server = _serve(tmp_path)
    upstream = server.server_address[1]
    try:
        port = await relay_port(upstream)
        unchanged = {"if-modified-since": formatdate(usegmt=True)}
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
            first = await client.get("/", headers={"accept": "text/html"})
            again = await client.get("/", headers={"accept": "text/html", **unchanged})
            script = await client.get("/main.js")
            script_again = await client.get("/main.js", headers=unchanged)
        assert again.status_code == 200
        assert _load_id(again) != _load_id(first)
        assert latest_load(upstream) == _load_id(again)
        assert again.headers["cache-control"] == "no-store" and "last-modified" not in again.headers
        assert "last-modified" in script.headers and "cache-control" not in script.headers
        assert script_again.status_code == 304
    finally:
        await asyncio.to_thread(server.shutdown)


async def test_a_replaced_page_that_finishes_last_is_not_the_page_shown():
    """A frame loaded twice in a row: the first request's answer comes after the second's."""
    first_asked, let_first_go = threading.Event(), threading.Event()

    class Pages(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/?first":
                first_asked.set()
                let_first_go.wait(10)
            body = b"<html><head></head></html>"
            self.send_response(200)
            self.send_header("content-type", "text/html")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pages)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    upstream = server.server_address[1]
    try:
        port = await relay_port(upstream)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
            replaced = asyncio.create_task(client.get("/?first"))
            assert await asyncio.to_thread(first_asked.wait, 10)
            shown = await client.get("/")
            let_first_go.set()
            assert _load_id(await replaced) != _load_id(shown)
        assert latest_load(upstream) == _load_id(shown)
    finally:
        let_first_go.set()
        await asyncio.to_thread(server.shutdown)
