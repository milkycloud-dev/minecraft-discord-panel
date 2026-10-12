"""Server List Ping: the same request the multiplayer screen makes. No credentials needed.

The hosting puts HAProxy with proxy-protocol in front of the game port, so the direct
address does not answer a plain ping; use the domain that the players use.
"""
import asyncio
import json
import struct
import time

PROTOCOL = 770  # any recent protocol number works for a status request


def varint(n):
    out = b""
    while True:
        byte = n & 0x7F
        n >>= 7
        out += bytes([byte | (0x80 if n else 0)])
        if not n:
            return out


def packet(data):
    return varint(len(data)) + data


async def read_varint(reader):
    n = shift = 0
    while True:
        b = (await reader.readexactly(1))[0]
        n |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            return n
        if shift > 35:
            raise ValueError("varint too long")


def motd_text(desc):
    """Plain text of a chat component (string or object with extra)."""
    if isinstance(desc, str):
        return desc
    if isinstance(desc, dict):
        return desc.get("text", "") + "".join(motd_text(x) for x in desc.get("extra", []))
    if isinstance(desc, list):
        return "".join(motd_text(x) for x in desc)
    return ""


async def ping(host, port, timeout=6.0):
    """Returns {"online", "max", "version", "protocol", "motd", "sample", "latency_ms"}."""
    t0 = time.monotonic()
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    try:
        handshake = (b"\x00" + varint(PROTOCOL) + varint(len(host.encode())) + host.encode()
                     + struct.pack(">H", port) + b"\x01")
        writer.write(packet(handshake) + packet(b"\x00"))
        await writer.drain()
        await asyncio.wait_for(read_varint(reader), timeout)   # packet length
        await asyncio.wait_for(read_varint(reader), timeout)   # packet id
        length = await asyncio.wait_for(read_varint(reader), timeout)
        raw = await asyncio.wait_for(reader.readexactly(length), timeout)
    finally:
        writer.close()
    data = json.loads(raw.decode("utf-8", "replace"))
    players = data.get("players") or {}
    version = data.get("version") or {}
    return {
        "online": players.get("online"),
        "max": players.get("max"),
        "sample": [p.get("name") for p in players.get("sample") or [] if p.get("name")],
        "version": version.get("name", ""),
        "protocol": version.get("protocol"),
        "motd": " ".join(motd_text(data.get("description", "")).split()),
        "latency_ms": int((time.monotonic() - t0) * 1000),
    }
