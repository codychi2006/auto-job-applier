"""The app's side of its Chrome extension (extension/ in the repo).

The extension keeps one WebSocket open to /ext. The app sends it steps to run in a tab of C's own Chrome
({"id", "op": "eval" | "file", "tab", ...}) and it answers {"id", "ok", "result" | "error"}. The box's buttons
come the other way as {"type": "fill" | "add" | "save" | "next", "tab", "job"?, "values"?}, and are handled
like the LinkedIn box's, by an OnsiteAssistant working the tab through RemotePage.

Only the extension may connect: the WebSocket and the box's script check the Origin header, which a web page
can't forge, so no site C visits can talk to the app this way.
"""
import asyncio
import itertools
import threading
from concurrent.futures import Future, TimeoutError as FutureTimeout

from starlette.websockets import WebSocket, WebSocketDisconnect

from .extpage import ExtensionGone, ExtSession, RemotePage

# Pinned by the "key" in extension/manifest.json, so the id is the same wherever C loads the folder from.
EXT_ID = "fhcbfneakpbknlkakbmejbembkhlpbpb"
ORIGIN = f"chrome-extension://{EXT_ID}"
PING_SECONDS = 20  # also keeps the extension's service worker awake


def from_extension(headers) -> bool:
    return (headers.get("origin") or "") == ORIGIN


class Bridge:
    def __init__(self):
        self._lock = threading.Lock()
        self._ws: WebSocket | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending: dict[int, Future] = {}
        self._pages: dict[int, RemotePage] = {}
        self._ids = itertools.count(1)

    def reset(self) -> None:
        with self._lock:
            self._ws = self._loop = None
            self._fail_pending()
            self._pages.clear()

    def _fail_pending(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(ExtensionGone("The Chrome extension disconnected."))
        self._pending.clear()

    def connected(self) -> bool:
        return self._ws is not None

    def page(self, tab: int) -> RemotePage:
        with self._lock:
            p = self._pages.get(tab)
            if p is None:
                p = self._pages[tab] = RemotePage(self, tab)
            return p

    def request(self, msg: dict, timeout: float = 60) -> dict:
        """Send one step to the extension and wait for its answer. Call from a worker thread, never the loop."""
        with self._lock:
            ws, loop = self._ws, self._loop
            if ws is None:
                raise ExtensionGone("The Chrome extension isn't connected. Open Chrome, and check the extension is on.")
            mid = next(self._ids)
            fut: Future = Future()
            self._pending[mid] = fut
        try:
            asyncio.run_coroutine_threadsafe(ws.send_json({**msg, "id": mid}), loop).result(10)
            return fut.result(timeout)
        except FutureTimeout:
            raise ExtensionGone("The Chrome extension didn't answer.") from None
        finally:
            with self._lock:
                self._pending.pop(mid, None)

    async def serve(self, ws: WebSocket) -> None:
        if not from_extension(ws.headers):
            await ws.close(code=1008)
            return
        await ws.accept()
        with self._lock:
            self._fail_pending()  # a reconnect: whatever the old socket owed won't come
            self._ws, self._loop = ws, asyncio.get_running_loop()

        async def ping():
            while True:
                await asyncio.sleep(PING_SECONDS)
                await ws.send_json({"type": "ping"})
        pinger = asyncio.create_task(ping())
        try:
            while True:
                msg = await ws.receive_json()
                if not isinstance(msg, dict):
                    continue
                if "id" in msg:
                    with self._lock:
                        fut = self._pending.get(msg["id"])
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                elif msg.get("type"):
                    handle_event(msg)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            pinger.cancel()
            with self._lock:
                if self._ws is ws:
                    self._ws = self._loop = None
                    self._fail_pending()


BRIDGE = Bridge()
_SESSION = ExtSession()
_assistant = None
_assistant_lock = threading.Lock()


def assistant():
    """The OnsiteAssistant for tabs in C's own Chrome (made on first use, like the app's browser)."""
    global _assistant
    with _assistant_lock:
        if _assistant is None:
            from . import db, onsite
            _assistant = onsite.OnsiteAssistant(
                lambda: _SESSION, resume_path=lambda: (db.get_resume() or {"path": None})["path"])
        return _assistant


def handle_event(event: dict) -> None:
    """A press of one of the box's buttons. The assistant's handlers return at once (they work on a thread)."""
    kind, tab = event.get("type"), event.get("tab")
    if kind not in ("fill", "add", "save", "next") or not isinstance(tab, int):
        return
    a = assistant()
    page = BRIDGE.page(tab)
    if event.get("job"):
        try:
            a._jobs[id(page)] = int(event["job"])
        except (TypeError, ValueError):
            pass
    if kind == "next":
        a.next(page, event.get("values") or {})
    else:
        getattr(a, kind)(page)
