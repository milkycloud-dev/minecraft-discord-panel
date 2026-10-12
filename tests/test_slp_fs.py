import asyncio

import pytest

from panel.remotefs import SftpError, norm
from panel.slp import motd_text, packet, read_varint, varint


def test_varint_roundtrip():
    class R:
        def __init__(self, data):
            self.data = data

        async def readexactly(self, n):
            out, self.data = self.data[:n], self.data[n:]
            return out

    for n in (0, 1, 127, 128, 300, 770, 2 ** 21, 2 ** 31 - 1):
        assert asyncio.run(read_varint(R(varint(n)))) == n
    assert packet(b"\x00") == b"\x01\x00"


def test_motd_text_flattens_components():
    desc = {"text": "", "extra": [{"text": "I", "color": "#f00"}, {"text": "N"}, ["F", {"text": "L"}]]}
    assert motd_text(desc) == "INFL"
    assert motd_text("plain") == "plain"


def test_norm_paths():
    assert norm("/plugins/") == "plugins"
    assert norm("plugins\\LinkGate\\config.yml") == "plugins/LinkGate/config.yml"
    assert norm("") == "."
    assert norm("./a/../b") == "b"
    with pytest.raises(SftpError):
        norm("../etc/passwd")
