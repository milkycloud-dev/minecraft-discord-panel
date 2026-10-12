"""Pure text helpers: log line cleanup, batching into Discord messages, server.properties edits."""
import re
from datetime import datetime, timedelta, timezone

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
MC_COLOR_RE = re.compile(r"§[0-9a-fk-orx]", re.IGNORECASE)
LEVEL_RE = re.compile(r"/(WARN|ERROR|FATAL)\]")
DONE_RE = re.compile(r"\]: Done \([\d.]+s\)!")
STOP_RE = re.compile(r"\]: Stopping (the )?server")

MSG_LIMIT = 1900           # Discord allows 2000; leave room for the code fence
LINE_LIMIT = 300           # longer log lines are cut, the console channel is not a file viewer


def msk(offset_hours=3):
    return timezone(timedelta(hours=offset_hours))


def fmt_dt(ts, offset_hours=3, fmt="%d.%m.%Y %H:%M:%S"):
    return datetime.fromtimestamp(ts, msk(offset_hours)).strftime(fmt)


def fmt_duration(seconds):
    seconds = int(max(0, seconds))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    if d:
        return "%dд %dч %dм" % (d, h, m)
    if h:
        return "%dч %dм" % (h, m)
    return "%dм %dс" % (m, s)


def human(n):
    for unit in ("Б", "КиБ", "МиБ", "ГиБ"):
        if n < 1024:
            return ("%d %s" if unit == "Б" else "%.1f %s") % (n, unit)
        n /= 1024
    return "%.1f ТиБ" % n


def clean_line(line):
    """Strip ANSI and Minecraft colour codes, neutralise code fences, cut very long lines."""
    s = ANSI_RE.sub("", str(line))
    s = MC_COLOR_RE.sub("", s).replace("```", "'''").replace("\r", "")
    s = s.rstrip()
    if len(s) > LINE_LIMIT:
        s = s[:LINE_LIMIT - 1] + "…"
    return s


def colorize(line):
    """SGR colour for Discord ```ansi blocks: WARN amber, ERROR red, everything else plain."""
    m = LEVEL_RE.search(line)
    if not m:
        return line
    code = "33" if m.group(1) == "WARN" else "31"
    return "\x1b[%sm%s\x1b[0m" % (code, line)


MD_ESCAPE_RE = re.compile(r"([\\*_~|`])")


def escape_md(text):
    return MD_ESCAPE_RE.sub(r"\\\1", text)


def small_line(line):
    """One log line as Discord subtext (`-# `): small grey text, a lot more fits on a phone.
    WARN and ERROR lines get a coloured dot in front since colour codes do not work here."""
    m = LEVEL_RE.search(line)
    mark = "" if not m else ("🟡 " if m.group(1) == "WARN" else "🔴 ")
    return "-# " + mark + escape_md(line)


def render_line(line, style="small"):
    return small_line(line) if style == "small" else colorize(line)


def render_batch(lines, style="small"):
    """`small`: subtext lines, sent through a webhook. `ansi`: one ```ansi code block."""
    if style == "small":
        return "\n".join(small_line(l) for l in lines)
    return "```ansi\n%s\n```" % "\n".join(colorize(l) for l in lines)


class Batcher:
    """Collects log lines, hands them out in groups of `size` (fewer after `flush_sec` of quiet).

    Groups are also cut so the rendered message stays under Discord's limit.
    """

    def __init__(self, size=10, flush_sec=8.0, style="small"):
        self.size = max(1, size)
        self.flush_sec = flush_sec
        self.style = style
        self.buf = []   # (text, added_at)

    def add(self, line, now):
        text = clean_line(line)
        if text.strip():
            self.buf.append((text, now))

    def pop(self, now, force=False):
        """Return the ready groups (each a list of lines): full groups of `size`, and the
        rest when the oldest waiting line is older than `flush_sec` or `force` is set."""
        groups = []
        while len(self.buf) >= self.size:
            groups.append([t for t, _ in self.buf[:self.size]])
            self.buf = self.buf[self.size:]
        if self.buf and (force or now - self.buf[0][1] >= self.flush_sec):
            groups.append([t for t, _ in self.buf])
            self.buf = []
        return [g for grp in groups for g in split_group(grp, style=self.style)]

    def pending(self):
        return len(self.buf)


def split_group(lines, limit=MSG_LIMIT, style="small"):
    """Cut one group further if the rendered text would not fit into one message."""
    out, cur, cur_len = [], [], 0
    for line in lines:
        ln = len(render_line(line, style)) + 1
        if cur and cur_len + ln > limit:
            out.append(cur)
            cur, cur_len = [], 0
        cur.append(line)
        cur_len += ln
    if cur:
        out.append(cur)
    return out


# ---- server.properties -----------------------------------------------------------------------

def props_parse(text):
    """Ordered list of (key, value) for the real entries; comments are kept by props_set."""
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out.append((k.strip(), v))
    return out


def props_get(text, key):
    for k, v in props_parse(text):
        if k == key:
            return v
    return None


def props_set(text, key, value):
    """Replace the value of `key` in place, or append it. Everything else stays byte for byte."""
    lines = text.split("\n")
    done = False
    for i, raw in enumerate(lines):
        s = raw.strip()
        if s and not s.startswith("#") and "=" in s and s.split("=", 1)[0].strip() == key:
            lines[i] = "%s=%s" % (key, value)
            done = True
            break
    if not done:
        if lines and lines[-1] == "":
            lines.insert(len(lines) - 1, "%s=%s" % (key, value))
        else:
            lines.append("%s=%s" % (key, value))
    return "\n".join(lines)


def chunk_text(text, limit=1900):
    """Split text into pieces that fit into a Discord message, preferring line breaks."""
    out = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        out.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        out.append(text)
    return out
