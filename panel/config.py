"""Settings from the environment. Secrets come from env only, nothing is baked into the image."""
import os
from dataclasses import dataclass


def _need(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit("%s is not set" % name)
    return value


def _int(name, default):
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class Config:
    discord_token: str
    guild_id: int
    admin_ids: tuple
    linkgate_url: str
    console_secret: str
    sftp_host: str
    sftp_port: int
    sftp_user: str
    sftp_password: str
    server_name: str = "Minecraft"   # title of the panel embed and of the console webhook
    category: str = "🕹 Панель сервера"
    game_host: str = ""             # what players connect to; empty: no server list ping
    game_port: int = 25565
    game_direct: str = ""           # extra address shown in the panel, e.g. the raw ip:port
    batch_lines: int = 10          # console lines per Discord message
    flush_sec: float = 8.0         # send a partial batch after this many seconds of quiet
    console_style: str = "small"   # "small": subtext through a webhook; "ansi": code block by the bot
    poll_sec: float = 2.0          # how often the LinkGate log is polled
    refresh_sec: int = 60          # panel refresh period
    files_refresh_sec: int = 600   # ops/whitelist/bans re-read from SFTP
    data_dir: str = "/data"
    tz_offset: int = 3             # Moscow

    @classmethod
    def from_env(cls):
        admins = tuple(int(x) for x in os.environ.get("ADMIN_IDS", "").replace(" ", "").split(",") if x)
        return cls(
            discord_token=_need("DISCORD_BOT_TOKEN"),
            guild_id=int(_need("DISCORD_GUILD_ID")),
            admin_ids=admins,
            linkgate_url=_need("LINKGATE_URL").rstrip("/"),
            console_secret=_need("LINKGATE_CONSOLE_SECRET"),
            sftp_host=_need("SFTP_HOST"),
            sftp_port=_int("SFTP_PORT", 7477),
            sftp_user=_need("SFTP_USER"),
            sftp_password=_need("SFTP_PASSWORD"),
            server_name=os.environ.get("SERVER_NAME", "").strip() or "Minecraft",
            category=os.environ.get("PANEL_CATEGORY", "").strip() or "🕹 Панель сервера",
            game_host=os.environ.get("GAME_HOST", "").strip(),
            game_port=_int("GAME_PORT", 25565),
            game_direct=os.environ.get("GAME_DIRECT", "").strip(),
            batch_lines=max(1, min(40, _int("CONSOLE_BATCH", 10))),
            flush_sec=float(os.environ.get("CONSOLE_FLUSH_SEC", "8") or 8),
            console_style="ansi" if os.environ.get("CONSOLE_STYLE", "").strip().lower() == "ansi" else "small",
            poll_sec=float(os.environ.get("CONSOLE_POLL_SEC", "2") or 2),
            refresh_sec=max(20, _int("REFRESH_SEC", 60)),
            files_refresh_sec=max(60, _int("FILES_REFRESH_SEC", 600)),
            data_dir=os.environ.get("DATA_DIR", "/data"),
            tz_offset=_int("TZ_OFFSET_HOURS", 3),
        )
