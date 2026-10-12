from panel.textutil import (DONE_RE, STOP_RE, Batcher, chunk_text, clean_line, colorize, fmt_duration, props_get,
                            props_set, render_batch, split_group)


def test_clean_line_strips_codes_and_fences():
    assert clean_line("\x1b[31m[12:00:00] [Server thread/ERROR]: x\x1b[0m") == "[12:00:00] [Server thread/ERROR]: x"
    assert clean_line("§aHello §r```world") == "Hello '''world"
    assert len(clean_line("a" * 1000)) == 300


def test_colorize_levels():
    assert colorize("[x] [Server thread/WARN]: w").startswith("\x1b[33m")
    assert colorize("[x] [Server thread/ERROR]: e").startswith("\x1b[31m")
    assert colorize("[x] [Server thread/INFO]: i") == "[x] [Server thread/INFO]: i"


def test_batcher_groups_of_ten_and_flush():
    b = Batcher(size=10, flush_sec=8)
    for i in range(25):
        b.add("line %d" % i, now=100.0)
    groups = b.pop(now=100.0)
    assert [len(g) for g in groups] == [10, 10]
    assert b.pending() == 5
    assert b.pop(now=105.0) == []            # 5 s of quiet: still waiting
    groups = b.pop(now=108.0)                # 8 s: partial batch goes out
    assert [len(g) for g in groups] == [5]
    assert groups[0][0] == "line 20"
    assert b.pending() == 0


def test_batcher_force_and_blank_lines():
    b = Batcher(size=10, flush_sec=8)
    b.add("   ", now=0)
    b.add("x", now=0)
    assert b.pending() == 1
    assert b.pop(now=0, force=True) == [["x"]]


def test_split_group_respects_message_limit():
    lines = ["y" * 290] * 10          # 10 lines near the line cap: 2900 chars, must be split
    for style in ("small", "ansi"):
        parts = split_group(lines, style=style)
        assert len(parts) >= 2
        assert all(len(render_batch(p, style)) <= 2000 for p in parts)
        assert sum(len(p) for p in parts) == 10


def test_render_batch_ansi_block():
    out = render_batch(["a", "b"], "ansi")
    assert out.startswith("```ansi\n") and out.endswith("\n```")


def test_render_batch_small_text():
    out = render_batch(["[x] [Server thread/INFO]: a_b *c*", "[x] [Server thread/WARN]: w", "[x] [Server thread/ERROR]: e"])
    lines = out.split("\n")
    assert lines[0] == "-# [x] [Server thread/INFO]: a\\_b \\*c\\*"
    assert lines[1].startswith("-# 🟡 ") and lines[2].startswith("-# 🔴 ")
    assert all(l.startswith("-# ") for l in lines)


def test_lifecycle_patterns():
    assert DONE_RE.search('[04:04:02] [Server thread/INFO]: Done (48.398s)! For help, type "help"')
    assert STOP_RE.search("[04:00:00] [Server thread/INFO]: Stopping server")
    assert STOP_RE.search("[04:00:00] [Server thread/INFO]: Stopping the server")
    assert not DONE_RE.search("[04:04:02] [Server thread/INFO]: Done loading plugins")


def test_props_set_replaces_in_place_and_appends():
    text = "#comment\nview-distance=24\nmotd=hi=there\n"
    out = props_set(text, "view-distance", "12")
    assert out == "#comment\nview-distance=12\nmotd=hi=there\n"
    assert props_get(out, "motd") == "hi=there"
    out2 = props_set(out, "new-key", "1")
    assert out2.endswith("motd=hi=there\nnew-key=1\n")
    assert props_get(out2, "missing") is None


def test_chunk_text_and_duration():
    parts = chunk_text("\n".join(["x" * 100] * 50), limit=1000)
    assert all(len(p) <= 1000 for p in parts)
    assert "".join(p.replace("\n", "") for p in parts) == "x" * 5000
    assert fmt_duration(59) == "0м 59с"
    assert fmt_duration(3600 * 5 + 60 * 7) == "5ч 7м"
    assert fmt_duration(86400 * 2 + 3600) == "2д 1ч 0м"
