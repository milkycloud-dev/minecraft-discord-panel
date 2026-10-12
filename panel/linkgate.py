"""Client of the LinkGate backend remote console (CONSOLE_SECRET routes).

  GET  /console/log?after=N&limit=M  log lines after id N (after=-1: the last M)
  POST /console/send {cmd, by}       queue a command for the plugin
  GET  /console/cmd?id=N             state of a queued command
  GET  /console/status               last state the plugin pushed (backend 1.1.1+)
"""
import asyncio
import time

import aiohttp


class LinkGateError(Exception):
    pass


class LinkGate:
    def __init__(self, url, secret, timeout=20):
        self.url = url.rstrip("/")
        self.headers = {"Authorization": "Bearer " + secret, "User-Agent": "vanilla-panel/1.0"}
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self._session = None

    async def session(self):
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(headers=self.headers, timeout=self.timeout)
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def _req(self, method, path, body=None):
        s = await self.session()
        try:
            async with s.request(method, self.url + path, json=body) as resp:
                if resp.status >= 400:
                    text = (await resp.text())[:200]
                    raise LinkGateError("backend answered %d: %s" % (resp.status, text))
                return await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise LinkGateError("backend unreachable: %s" % e) from e

    async def log_after(self, after, limit=500):
        data = await self._req("GET", "/console/log?after=%d&limit=%d" % (after, limit))
        return data.get("lines") or []

    async def last_id(self):
        lines = await self.log_after(-1, 1)
        return lines[-1]["id"] if lines else 0

    async def send(self, cmd, by):
        data = await self._req("POST", "/console/send", {"cmd": cmd, "by": by[:64]})
        return int(data["id"])

    async def cmd(self, cid):
        return await self._req("GET", "/console/cmd?id=%d" % cid)

    async def status(self):
        try:
            return await self._req("GET", "/console/status")
        except LinkGateError as e:
            if "404" in str(e):
                return {}
            raise

    async def run(self, cmd, by, wait=30, tail=4.0):
        """Queue a command, wait for the plugin to take it, then collect the log lines that
        followed. Returns (state dict, lines) where state has ok/result/done_at."""
        after = await self.last_id()
        cid = await self.send(cmd, by)
        deadline = time.monotonic() + wait
        state = {"id": cid}
        while time.monotonic() < deadline:
            state = await self.cmd(cid)
            if state.get("done_at"):
                break
            await asyncio.sleep(1)
        lines = []
        if state.get("done_at"):
            end = time.monotonic() + tail
            while time.monotonic() < end:
                fresh = await self.log_after(after, 500)
                if fresh:
                    lines.extend(r["line"] for r in fresh)
                    after = fresh[-1]["id"]
                await asyncio.sleep(1)
        return state, lines
