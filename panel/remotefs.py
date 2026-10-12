"""Files of the game server over SFTP. The hosting gives no shell, SFTP only.

Every call opens its own connection and closes it: the hosting drops idle sessions and
sometimes hangs a handshake, so there is a retry around connect. Paths are relative to the
server root and use forward slashes. Blocking; the bot calls these through asyncio.to_thread.
"""
import io
import posixpath
import socket
import stat
import time

import paramiko

MAX_READ = 8 * 1024 * 1024   # Discord upload limit for a bot without boosts


class SftpError(Exception):
    pass


def norm(path):
    """Clean a user supplied path: no leading slash, no .. segments, forward slashes."""
    p = posixpath.normpath(str(path).replace("\\", "/").strip())
    p = p.lstrip("/")
    if p in ("", "."):
        return "."
    if p.startswith("../") or p == "..":
        raise SftpError("путь выходит за корень сервера")
    return p


class Sftp:
    def __init__(self, host, port, user, password, attempts=3, timeout=25):
        self.host, self.port, self.user, self.password = host, port, user, password
        self.attempts, self.timeout = attempts, timeout
        self.t = None
        self.s = None

    def __enter__(self):
        last = None
        for attempt in range(self.attempts):
            try:
                sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
                t = paramiko.Transport(sock)
                t.banner_timeout = self.timeout
                t.set_keepalive(15)
                t.connect(username=self.user, password=self.password)
                self.t = t
                self.s = paramiko.SFTPClient.from_transport(t)
                self.s.get_channel().settimeout(120)
                return self
            except Exception as e:
                last = e
                time.sleep(2 * (attempt + 1))
        raise SftpError("SFTP %s:%d недоступен: %s" % (self.host, self.port, last))

    def __exit__(self, *exc):
        try:
            if self.s:
                self.s.close()
        finally:
            if self.t:
                self.t.close()

    # ---- read ------------------------------------------------------------------------------

    def ls(self, path):
        """[(name, is_dir, size, mtime)] sorted folders first."""
        path = norm(path)
        try:
            entries = self.s.listdir_attr(path)
        except FileNotFoundError:
            raise SftpError("нет такой папки: %s" % path)
        except OSError as e:
            raise SftpError("не могу открыть %s: %s" % (path, e))
        rows = [(e.filename, stat.S_ISDIR(e.st_mode), e.st_size, e.st_mtime) for e in entries]
        rows.sort(key=lambda r: (not r[1], r[0].lower()))
        return rows

    def stat(self, path):
        path = norm(path)
        try:
            e = self.s.stat(path)
        except FileNotFoundError:
            raise SftpError("нет такого файла: %s" % path)
        return {"size": e.st_size, "mtime": e.st_mtime, "dir": stat.S_ISDIR(e.st_mode)}

    def read(self, path, limit=MAX_READ):
        path = norm(path)
        info = self.stat(path)
        if info["dir"]:
            raise SftpError("%s это папка" % path)
        if info["size"] > limit:
            raise SftpError("%s весит %d байт, лимит %d" % (path, info["size"], limit))
        with self.s.open(path, "rb") as f:
            f.prefetch()
            return f.read()

    def read_text(self, path, limit=2 * 1024 * 1024):
        return self.read(path, limit).decode("utf-8", "replace")

    # ---- write -----------------------------------------------------------------------------

    def write(self, path, data, backup=True):
        """Upload bytes. The old file, if any, is renamed to .bak-<utc time> first.
        Returns (bak name or None, size written as read back from the server)."""
        path = norm(path)
        bak = None
        try:
            self.s.stat(path)
            exists = True
        except FileNotFoundError:
            exists = False
        if exists and backup:
            bak = path + time.strftime(".bak-%Y%m%d%H%M%S", time.gmtime())
            self.s.rename(path, bak)
        self.s.putfo(io.BytesIO(data), path, confirm=True)
        size = self.s.stat(path).st_size
        if size != len(data):
            raise SftpError("после заливки размер %d, ожидалось %d" % (size, len(data)))
        return bak, size

    def mkdir(self, path):
        path = norm(path)
        self.s.mkdir(path)

    def rename(self, src, dst):
        src, dst = norm(src), norm(dst)
        try:
            self.s.stat(src)
        except FileNotFoundError:
            raise SftpError("нет такого пути: %s" % src)
        self.s.rename(src, dst)

    def remove(self, path):
        path = norm(path)
        info = self.stat(path)
        if info["dir"]:
            raise SftpError("папки не удаляю, перенеси в old/ через mv")
        self.s.remove(path)
