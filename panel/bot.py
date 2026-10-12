"""Discord side: private category with the panel, the console feed, players, files and journal."""
import asyncio
import io
import json
import logging
import re
import time
from typing import Literal, Optional

import discord
from discord import app_commands

from .linkgate import LinkGate, LinkGateError
from .remotefs import MAX_READ, Sftp, SftpError, norm
from .slp import ping
from .state import State
from .textutil import (DONE_RE, STOP_RE, Batcher, chunk_text, clean_line, fmt_dt, fmt_duration, human,
                       props_get, props_parse, props_set, render_batch)

log = logging.getLogger("vp")

CH_PANEL, CH_CONSOLE, CH_PLAYERS, CH_FILES, CH_LOG = "панель", "консоль", "игроки", "файлы", "журнал"
GREEN, BLUE, AMBER, RED, GREY = 0x3BA55D, 0x4F7CFF, 0xF0B232, 0xED4245, 0x80848E

# Commands that need a second click: the server cannot be started again from here.
CONFIRM_WORDS = {"stop", "restart", "shutdown"}
LOG_PREFIX_RE = re.compile(r"^\[\d\d:\d\d:\d\d(?:\.\d+)?\] \[[^\]]*\]: ")
JSON_FILES = ("ops.json", "whitelist.json", "banned-players.json", "banned-ips.json")
PLAYER_ACTIONS = {
    "kick": "kick {nick} {reason}",
    "ban": "ban {nick} {reason}",
    "unban": "unban {nick}",
    "mute": "mute {nick} {reason}",
    "unmute": "unmute {nick}",
    "op": "op {nick}",
    "deop": "deop {nick}",
    "whitelist add": "whitelist add {nick}",
    "whitelist remove": "whitelist remove {nick}",
}


def strip_prefix(line):
    return LOG_PREFIX_RE.sub("", clean_line(line))


def code(text, lang=""):
    return "```%s\n%s\n```" % (lang, text if text.strip() else "(пусто)")


class App:
    def __init__(self, cfg):
        self.cfg = cfg
        self.state = State(cfg.data_dir + "/state.json")
        self.lg = LinkGate(cfg.linkgate_url, cfg.console_secret)
        self.sftp_sem = asyncio.Semaphore(2)
        self.panel_lock = asyncio.Lock()
        self.last_status = {}
        self.last_slp = None
        self.files_cache = {}
        self.guild_obj = discord.Object(id=cfg.guild_id)
        intents = discord.Intents.default()
        intents.message_content = True
        self.client = discord.Client(intents=intents)
        self.tree = Tree(self.client, self)
        self.client.setup_hook = self.setup_hook
        self.client.on_ready = self.on_ready
        self.client.on_message = self.on_message
        self.guild = None
        self.owner_id = None
        self.ready_once = False
        self.lg_error_at = 0
        self.register_commands()

    # ---- startup -------------------------------------------------------------------------------

    async def setup_hook(self):
        self.client.add_view(PanelView(self))
        self.client.add_view(PlayersView(self))

    async def on_ready(self):
        if self.ready_once:
            return
        self.ready_once = True
        self.guild = self.client.get_guild(self.cfg.guild_id) or await self.client.fetch_guild(self.cfg.guild_id)
        self.owner_id = self.guild.owner_id
        await self.ensure_channels()
        try:
            synced = await self.tree.sync(guild=self.guild_obj)
            log.info("synced %d commands", len(synced))
        except discord.HTTPException as e:
            log.error("command sync failed: %s", e)
        await self.bootstrap_lifecycle()
        await self.refresh_panel()
        await self.refresh_files_cache()
        await self.refresh_players()
        await self.post_log(self.embed("Панель запущена", GREY,
                                       "Вывод консоли %s, сборки по %d строк. Пинг %s, LinkGate %s." % (
                                           "включён" if self.state.get("feed") else "выключен",
                                           self.cfg.batch_lines,
                                           "%s:%d" % (self.cfg.game_host, self.cfg.game_port) if self.cfg.game_host else "выключен",
                                           self.cfg.linkgate_url)))
        asyncio.create_task(self.feed())
        asyncio.create_task(self.refresher())
        asyncio.create_task(self.heartbeat())
        log.info("ready: guild=%s owner=%s", self.guild.name, self.owner_id)

    async def ensure_channels(self):
        guild = self.guild
        owner = guild.get_member(self.owner_id) or await guild.fetch_member(self.owner_id)
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True,
                                                  attach_files=True, manage_messages=True, add_reactions=True,
                                                  read_message_history=True),
            owner: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                               attach_files=True, use_application_commands=True),
        }
        for uid in self.cfg.admin_ids:
            try:
                m = guild.get_member(uid) or await guild.fetch_member(uid)
            except discord.NotFound:
                log.warning("admin %s is not on the server", uid)
                continue
            overwrites[m] = overwrites[owner]

        cat = guild.get_channel(self.state.get("category_id") or 0) or discord.utils.get(guild.categories, name=self.cfg.category)
        if cat is None:
            cat = await guild.create_category(self.cfg.category, overwrites=overwrites, reason="vanilla-panel")
        ids = {"category_id": cat.id}
        topics = {
            CH_PANEL: ("panel_channel_id", "Состояние сервера %s и кнопки управления" % self.cfg.server_name),
            CH_CONSOLE: ("console_channel_id", "Полный вывод консоли сервера сборками по %d строк. Сообщение сюда "
                                               "выполняется как команда консоли" % self.cfg.batch_lines),
            CH_PLAYERS: ("players_channel_id", "Онлайн, операторы, белый список, баны. Действия: /player"),
            CH_FILES: ("files_channel_id", "Файлы и настройки сервера: /files, /config. Результаты пишутся сюда"),
            CH_LOG: ("log_channel_id", "Кто что нажал и какие команды отправил. Время по МСК"),
        }
        for name, (key, topic) in topics.items():
            ch = guild.get_channel(self.state.get(key) or 0) or discord.utils.get(guild.text_channels, name=name, category=cat)
            if ch is None:
                ch = await guild.create_text_channel(name, category=cat, overwrites=overwrites, topic=topic,
                                                     reason="vanilla-panel")
            ids[key] = ch.id
        self.state.update(**ids)

    async def bootstrap_lifecycle(self):
        """Find the last start and stop in the log so the uptime is right after a restart of the bot."""
        if self.state.get("started_at"):
            return
        try:
            lines = await self.lg.log_after(-1, 2000)
        except LinkGateError as e:
            log.warning("log unavailable at start: %s", e)
            return
        for row in lines:
            self.note_lifecycle(row)

    def note_lifecycle(self, row):
        line = row.get("line", "")
        if DONE_RE.search(line):
            self.state.update(started_at=row["at"])
        elif STOP_RE.search(line):
            self.state.update(stopped_at=row["at"])

    # ---- access and helpers --------------------------------------------------------------------

    def allowed(self, user_id):
        return user_id == self.owner_id or user_id in self.cfg.admin_ids

    def channel(self, key):
        return self.guild.get_channel(self.state.get(key) or 0)

    def embed(self, title, color, text="", fields=()):
        e = discord.Embed(title=title, description=text or None, color=color)
        for name, value in fields:
            e.add_field(name=name, value=value[:1024] if value else "-", inline=False)
        e.set_footer(text=fmt_dt(time.time(), self.cfg.tz_offset, "%d.%m.%Y %H:%M:%S") + " МСК")
        return e

    async def post_log(self, embed, content=None):
        ch = self.channel("log_channel_id")
        if ch:
            await ch.send(content=content, embed=embed, allowed_mentions=discord.AllowedMentions.none())

    async def audit(self, user, action, detail="", color=GREY):
        who = user.mention if user else "система"
        await self.post_log(self.embed(action, color, "%s: %s" % (who, detail) if detail else who))

    async def sftp(self, fn):
        """Run fn(sftp) in a thread on a fresh connection."""
        async with self.sftp_sem:
            def work():
                with Sftp(self.cfg.sftp_host, self.cfg.sftp_port, self.cfg.sftp_user, self.cfg.sftp_password) as s:
                    return fn(s)
            return await asyncio.to_thread(work)

    # ---- console -------------------------------------------------------------------------------

    async def run_console(self, cmd, user, tail=4.0):
        """Queue a command; returns (state, cleaned output lines without the log prefix)."""
        by = "discord:%s" % (user.name if user else "panel")
        state, lines = await self.lg.run(cmd, by, tail=tail)
        return state, [strip_prefix(l) for l in lines]

    def result_text(self, cmd, state, lines):
        cid = state.get("id", "?")
        if not state.get("done_at"):
            return "`%s` #%s: сервер не забрал команду за 30 с. Сервер выключен или LinkGate без консоли." % (cmd, cid)
        head = "`%s` #%s: %s" % (cmd, cid, "выполнена" if state.get("ok") else "ошибка: %s" % (state.get("result") or "")[:200])
        if lines:
            body = "\n".join(lines)
            return head + "\n" + code(chunk_text(body, 1700)[0])
        return head

    async def on_message(self, message):
        if message.author.bot or message.guild is None or message.channel.id != self.state.get("console_channel_id"):
            return
        cmd = message.content.strip().lstrip("/").strip()
        if not cmd:
            return
        if not self.allowed(message.author.id):
            await message.add_reaction("🚫")
            await self.audit(message.author, "Отказано: консоль", "`%s`" % cmd[:200], RED)
            return
        if cmd.split()[0].lower() in CONFIRM_WORDS:
            await message.reply(
                "`%s` остановит сервер, а включить его снова можно только из панели хостинга. Точно?" % cmd,
                view=ConfirmView(self, lambda i: self.console_from_message(message, cmd), label="Да, выполнить"),
                mention_author=False)
            return
        await self.console_from_message(message, cmd)

    async def console_from_message(self, message, cmd):
        try:
            await message.add_reaction("⏳")
        except discord.HTTPException:
            pass
        try:
            state, _ = await self.run_console(cmd, message.author, tail=0)
            mark = "✅" if state.get("done_at") and state.get("ok") else ("⚠️" if state.get("done_at") else "❌")
        except LinkGateError as e:
            state, mark = {"error": str(e)}, "❌"
            await message.reply("LinkGate: %s" % e, mention_author=False)
        try:
            await message.remove_reaction("⏳", self.guild.me)
            await message.add_reaction(mark)
        except discord.HTTPException:
            pass
        await self.audit(message.author, "Команда консоли", "`%s` #%s %s" % (cmd[:300], state.get("id", "?"), mark))

    async def console_webhook(self, recreate=False):
        """Webhook of the console channel. Lines go through it under the name "Консоль", like
        the hosting panel does, and as subtext so more of the log fits on a phone screen."""
        ch = self.channel("console_channel_id")
        url = self.state.get("console_webhook_url")
        if url and not recreate:
            return discord.Webhook.from_url(url, client=self.client)
        try:
            hooks = [w for w in await ch.webhooks() if w.user and w.user.id == self.client.user.id and w.token]
            hook = hooks[0] if hooks else None
            if hook is None or recreate:
                if hook is not None:
                    await hook.delete(reason="vanilla-panel: recreate")
                avatar = None
                try:
                    avatar = await self.client.user.display_avatar.read()
                except discord.HTTPException:
                    pass
                hook = await ch.create_webhook(name="Консоль %s" % self.cfg.server_name, avatar=avatar,
                                               reason="vanilla-panel")
            self.state.update(console_webhook_url=hook.url)
            return hook
        except discord.HTTPException as e:
            log.warning("webhook unavailable, falling back to bot messages: %s", e)
            return None

    async def post_console(self, group):
        """One batch of lines to the console channel: webhook with small text, or the bot itself."""
        ch = self.channel("console_channel_id")
        none = discord.AllowedMentions.none()
        if self.cfg.console_style == "small":
            hook = await self.console_webhook()
            if hook is not None:
                try:
                    await hook.send(render_batch(group, "small"), username="Консоль", allowed_mentions=none)
                    return
                except discord.NotFound:
                    hook = await self.console_webhook(recreate=True)
                    if hook is not None:
                        await hook.send(render_batch(group, "small"), username="Консоль", allowed_mentions=none)
                        return
            await ch.send(render_batch(group, "small"), allowed_mentions=none)
        else:
            await ch.send(render_batch(group, "ansi"), allowed_mentions=none)

    async def feed(self):
        """Poll the LinkGate log and post it to the console channel in batches."""
        batcher = Batcher(self.cfg.batch_lines, self.cfg.flush_sec, self.cfg.console_style)
        ch = self.channel("console_channel_id")
        last = self.state.get("last_log_id")
        try:
            newest = await self.lg.last_id()
            if last is None:
                last = newest
            elif newest - last > 300:
                await ch.send(embed=self.embed("Пропуск", GREY, "Пока панель не работала, в логе появилось около %d строк. "
                                                                 "Показываю только последние 50." % (newest - last)))
                last = max(last, newest - 50)
            self.state.update(last_log_id=last)
        except LinkGateError as e:
            log.warning("feed start: %s", e)
            last = last or 0
        while True:
            lines = []
            try:
                lines = await self.lg.log_after(last, 500)
                now = time.monotonic()
                for row in lines:
                    self.note_lifecycle(row)
                    if self.state.get("feed"):
                        batcher.add(row["line"], now)
                if lines:
                    last = lines[-1]["id"]
                for group in batcher.pop(time.monotonic()):
                    await self.post_console(group)
                if last != self.state.get("last_log_id"):
                    self.state.update(last_log_id=last)
                self.lg_error_at = 0
            except LinkGateError as e:
                if time.time() - self.lg_error_at > 600:
                    self.lg_error_at = time.time()
                    log.warning("feed: %s", e)
                    await self.post_log(self.embed("LinkGate недоступен", AMBER, str(e)[:500]))
                await asyncio.sleep(10)
            except discord.HTTPException as e:
                log.warning("feed send: %s", e)
                await asyncio.sleep(5)
            except Exception:
                log.exception("feed step failed")
                await asyncio.sleep(5)
            await asyncio.sleep(0.5 if len(lines) >= 500 else self.cfg.poll_sec)

    # ---- status and panel ----------------------------------------------------------------------

    async def gather(self):
        try:
            self.last_status = await self.lg.status() or {}
        except LinkGateError as e:
            self.last_status = {"error": str(e)}
        if self.cfg.game_host:
            try:
                self.last_slp = await ping(self.cfg.game_host, self.cfg.game_port)
            except Exception as e:
                self.last_slp = {"error": str(e) or e.__class__.__name__}
        return self.last_status, self.last_slp

    def panel_embed(self):
        st, slp = self.last_status or {}, self.last_slp or {}
        up = bool(slp) and "error" not in slp
        fresh = st and "error" not in st and (st.get("age") is None or st.get("age", 0) <= 90)
        if self.cfg.game_host:
            color = GREEN if up else RED
            head = ("🟢 В сети, ответ за %d мс" % slp["latency_ms"]) if up else (
                "🔴 Не отвечает на пинг (%s)" % slp.get("error", "нет данных"))
        else:
            color = GREEN if fresh else RED
            head = "🟢 Плагин на связи" if fresh else "🔴 Плагин молчит, сервер скорее всего выключен"
        e = discord.Embed(title=self.cfg.server_name, color=color, description=head)
        online = st.get("online", slp.get("online"))
        mx = st.get("max", slp.get("max"))
        names = ", ".join(st.get("players") or []) or ("никого" if online == 0 else "имена скрыты")
        e.add_field(name="Игроки", value="%s / %s\n%s" % (online if online is not None else "?", mx or "?", names[:900]))
        age = st.get("age")
        tps = st.get("tps")
        tps_text = ("%.1f" % tps) if isinstance(tps, (int, float)) else "нет данных"
        if age is not None and age > 90:
            tps_text += " (%s назад)" % fmt_duration(age)
        e.add_field(name="TPS", value=tps_text)
        started, stopped = self.state.get("started_at"), self.state.get("stopped_at")
        if started and (not stopped or stopped < started):
            upt = "%s, с %s" % (fmt_duration(time.time() - started), fmt_dt(started, self.cfg.tz_offset, "%d.%m %H:%M"))
        elif stopped:
            upt = "остановлен в %s" % fmt_dt(stopped, self.cfg.tz_offset, "%d.%m %H:%M")
        else:
            upt = "нет данных"
        e.add_field(name="Аптайм", value=upt)
        e.add_field(name="Ядро", value=slp.get("version") or "нет данных")
        addr = " ".join(x for x in ("`%s`" % self.cfg.game_host if self.cfg.game_host else "",
                                    "(%s)" % self.cfg.game_direct if self.cfg.game_direct else "") if x)
        if addr:
            e.add_field(name="Адрес", value=addr)
        if "error" in st:
            lg = "недоступен: %s" % st["error"][:150]
        elif st:
            flags = [("верификация", st.get("verification")), ("защита сессии", st.get("session")),
                     ("консоль", st.get("console")), ("AuthMe", st.get("authme"))]
            lg = ", ".join("%s %s" % (n, "вкл" if v else "выкл") for n, v in flags)
            waiting = st.get("waiting") or []
            if waiting:
                lg += "\nждут подтверждения: " + ", ".join(w.get("nick", "?") for w in waiting[:10])
            if age is not None and age > 90:
                lg += "\nплагин молчит %s" % fmt_duration(age)
        else:
            lg = "данных ещё нет"
        e.add_field(name="LinkGate %s" % (st.get("version") or ""), value=lg, inline=False)
        e.add_field(name="Вывод консоли", value="включён, по %d строк в сообщении, %s" % (
            self.cfg.batch_lines, "мелким текстом через вебхук" if self.cfg.console_style == "small" else "блоком кода")
            if self.state.get("feed") else "выключен (строки пропускаются)")
        e.set_footer(text="Обновлено %s МСК, раз в %d с" % (fmt_dt(time.time(), self.cfg.tz_offset, "%H:%M:%S"),
                                                            self.cfg.refresh_sec))
        return e

    async def refresh_panel(self):
        async with self.panel_lock:
            await self.gather()
            ch = self.channel("panel_channel_id")
            view = PanelView(self)
            mid = self.state.get("panel_message_id")
            if mid:
                try:
                    msg = await ch.fetch_message(mid)
                    await msg.edit(embed=self.panel_embed(), view=view)
                    return
                except discord.NotFound:
                    pass
            msg = await ch.send(embed=self.panel_embed(), view=view)
            self.state.update(panel_message_id=msg.id)

    # ---- players -------------------------------------------------------------------------------

    async def refresh_files_cache(self):
        def work(s):
            out = {"read_at": time.time()}
            for name in JSON_FILES:
                try:
                    out[name] = json.loads(s.read_text(name) or "[]")
                except SftpError as e:
                    out[name] = "ошибка: %s" % e
                except ValueError:
                    out[name] = "файл не JSON"
            try:
                out["white-list"] = props_get(s.read_text("server.properties"), "white-list")
            except SftpError:
                out["white-list"] = None
            return out
        try:
            self.files_cache = await self.sftp(work)
        except Exception as e:
            log.warning("files cache: %s", e)
            self.files_cache = {"error": str(e), "read_at": time.time()}

    def players_embed(self):
        st, fc = self.last_status or {}, self.files_cache or {}
        e = discord.Embed(title="Игроки", color=BLUE)
        online = st.get("players") or []
        e.add_field(name="В сети (%s/%s)" % (st.get("online", len(online)), st.get("max", "?")),
                    value=", ".join(online) if online else "никого", inline=False)

        def rows(key, fmt):
            data = fc.get(key)
            if isinstance(data, str):
                return data
            if not data:
                return "пусто"
            return "\n".join(fmt(x) for x in data[:30])[:1000] + ("\n…" if len(data) > 30 else "")

        e.add_field(name="Операторы (ops.json)", value=rows("ops.json", lambda o: "`%s` уровень %s" % (
            o.get("name"), o.get("level"))), inline=False)
        wl = fc.get("white-list")
        e.add_field(name="Белый список (%s)" % ("включён" if wl == "true" else "выключен" if wl == "false" else "?"),
                    value=rows("whitelist.json", lambda o: "`%s`" % o.get("name")), inline=False)
        e.add_field(name="Баны по нику (banned-players.json)", value=rows(
            "banned-players.json", lambda b: "`%s`: %s (%s, до %s)" % (
                b.get("name"), b.get("reason", ""), b.get("source", "?"), b.get("expires", "?"))), inline=False)
        e.add_field(name="Баны по IP (banned-ips.json)", value=rows(
            "banned-ips.json", lambda b: "`%s`: %s" % (b.get("ip"), b.get("reason", ""))), inline=False)
        if "error" in fc:
            e.add_field(name="SFTP", value=fc["error"][:300], inline=False)
        e.add_field(name="Примечание", value="Баны выдаёт LiteBans, их список: `/cmd banlist`. Действия над игроком: "
                                              "`/player`.", inline=False)
        e.set_footer(text="Онлайн по данным LinkGate, файлы прочитаны %s МСК" % (
            fmt_dt(fc.get("read_at", time.time()), self.cfg.tz_offset, "%H:%M:%S")))
        return e

    async def refresh_players(self):
        ch = self.channel("players_channel_id")
        view = PlayersView(self)
        mid = self.state.get("players_message_id")
        if mid:
            try:
                msg = await ch.fetch_message(mid)
                await msg.edit(embed=self.players_embed(), view=view)
                return
            except discord.NotFound:
                pass
        msg = await ch.send(embed=self.players_embed(), view=view)
        self.state.update(players_message_id=msg.id)

    # ---- background ----------------------------------------------------------------------------

    async def refresher(self):
        n = 0
        every = max(1, self.cfg.files_refresh_sec // self.cfg.refresh_sec)
        while True:
            await asyncio.sleep(self.cfg.refresh_sec)
            try:
                await self.refresh_panel()
                n += 1
                if n % every == 0:
                    await self.refresh_files_cache()
                await self.refresh_players()
            except Exception:
                log.exception("refresh failed")

    async def heartbeat(self):
        path = self.cfg.data_dir + "/heartbeat"
        while True:
            with open(path, "w") as f:
                f.write(str(int(time.time())))
            await asyncio.sleep(30)

    def run(self):
        self.client.run(self.cfg.discord_token, log_handler=None)

    # ---- actions shared by buttons and slash commands ------------------------------------------

    async def action_log(self, n):
        n = max(10, min(2000, n))
        lines = await self.lg.log_after(-1, n)
        text = "\n".join(clean_line(r["line"]) for r in lines)
        name = "console-%s.txt" % fmt_dt(time.time(), self.cfg.tz_offset, "%Y%m%d-%H%M%S")
        return discord.File(io.BytesIO(text.encode("utf-8")), filename=name), len(lines)

    async def action_plugins(self):
        rows = await self.sftp(lambda s: s.ls("plugins"))
        jars = [r for r in rows if not r[1] and (r[0].endswith(".jar") or ".jar." in r[0])]
        lines = ["%-48s %9s  %s" % (n[:48], human(sz), fmt_dt(mt, self.cfg.tz_offset, "%d.%m.%Y")) for n, _, sz, mt in jars]
        return jars, "\n".join(lines)

    async def action_props(self):
        text = await self.sftp(lambda s: s.read_text("server.properties"))
        return text, "\n".join("%s=%s" % kv for kv in props_parse(text))

    # ---- slash commands ------------------------------------------------------------------------

    def register_commands(self):
        tree, app, g = self.tree, self, self.guild_obj

        @tree.command(name="cmd", description="Команда консоли сервера (без /)", guild=g)
        @app_commands.describe(command="например list, tps, whitelist list")
        async def cmd(interaction: discord.Interaction, command: str):
            command = command.strip().lstrip("/")
            if not command:
                return await interaction.response.send_message("Пустая команда.", ephemeral=True)
            if command.split()[0].lower() in CONFIRM_WORDS:
                return await interaction.response.send_message(
                    "`%s` остановит сервер, а включить его снова можно только из панели хостинга. Точно?" % command,
                    view=ConfirmView(app, lambda i: app.slash_console(i, command), label="Да, выполнить"), ephemeral=True)
            await interaction.response.defer(thinking=True)
            await app.slash_console(interaction, command)

        @tree.command(name="log", description="Последние строки консоли файлом", guild=g)
        @app_commands.describe(lines="сколько строк, 10..2000")
        async def logcmd(interaction: discord.Interaction, lines: app_commands.Range[int, 10, 2000] = 200):
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                f, n = await app.action_log(lines)
            except LinkGateError as e:
                return await interaction.followup.send("LinkGate: %s" % e, ephemeral=True)
            await interaction.followup.send("Последние %d строк." % n, file=f, ephemeral=True)

        @tree.command(name="status", description="Состояние сервера", guild=g)
        async def status(interaction: discord.Interaction):
            await interaction.response.defer(ephemeral=True, thinking=True)
            await app.gather()
            await interaction.followup.send(embed=app.panel_embed(), ephemeral=True)

        @tree.command(name="players", description="Онлайн, операторы, белый список, баны", guild=g)
        async def players(interaction: discord.Interaction):
            await interaction.response.defer(ephemeral=True, thinking=True)
            await app.gather()
            await app.refresh_files_cache()
            await app.refresh_players()
            await interaction.followup.send(embed=app.players_embed(), ephemeral=True)

        @tree.command(name="player", description="Действие над игроком через консоль", guild=g)
        @app_commands.describe(action="что сделать", nick="ник игрока", reason="причина (kick, ban, mute)")
        async def player(interaction: discord.Interaction,
                         action: Literal["kick", "ban", "unban", "mute", "unmute", "op", "deop",
                                         "whitelist add", "whitelist remove"],
                         nick: str, reason: Optional[str] = None):
            nick = nick.strip()
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", nick):
                return await interaction.response.send_message("Странный ник.", ephemeral=True)
            command = PLAYER_ACTIONS[action].format(nick=nick, reason=(reason or "").strip()).strip()
            if action in ("ban", "deop"):
                return await interaction.response.send_message(
                    "Выполнить `%s`?" % command,
                    view=ConfirmView(app, lambda i: app.slash_console(i, command), label="Да"), ephemeral=True)
            await interaction.response.defer(thinking=True)
            await app.slash_console(interaction, command)

        @tree.command(name="plugins", description="Список jar в plugins/", guild=g)
        async def plugins(interaction: discord.Interaction):
            await interaction.response.defer(thinking=True)
            try:
                jars, text = await app.action_plugins()
            except (SftpError, ConnectionError) as e:
                return await interaction.followup.send("SFTP: %s" % e)
            await interaction.followup.send("plugins/: %d jar" % len(jars) + code(chunk_text(text, 1800)[0]))

        files = app_commands.Group(name="files", description="Файлы игрового сервера по SFTP")

        @files.command(name="ls", description="Содержимое папки")
        @app_commands.describe(path="папка от корня сервера, по умолчанию корень")
        async def f_ls(interaction: discord.Interaction, path: str = "."):
            await interaction.response.defer(thinking=True)
            try:
                rows = await app.sftp(lambda s: s.ls(path))
            except (SftpError, ConnectionError) as e:
                return await interaction.followup.send("SFTP: %s" % e)
            lines = ["%s %9s  %s  %s" % ("d" if d else "-", "" if d else human(sz),
                                         fmt_dt(mt, app.cfg.tz_offset, "%d.%m.%Y %H:%M"), n) for n, d, sz, mt in rows]
            text = "\n".join(lines) or "(пусто)"
            parts = chunk_text(text, 1800)
            await interaction.followup.send("`%s/`: %d записей" % (norm(path), len(rows)) + code(parts[0]))
            for p in parts[1:4]:
                await interaction.channel.send(code(p))

        @files.command(name="get", description="Скачать файл (до 8 МиБ)")
        @app_commands.describe(path="путь к файлу")
        async def f_get(interaction: discord.Interaction, path: str):
            await interaction.response.defer(thinking=True)
            try:
                data = await app.sftp(lambda s: s.read(path, MAX_READ))
            except (SftpError, ConnectionError) as e:
                return await interaction.followup.send("SFTP: %s" % e)
            name = norm(path).rsplit("/", 1)[-1]
            await interaction.followup.send("`%s`, %s" % (norm(path), human(len(data))),
                                            file=discord.File(io.BytesIO(data), filename=name))
            await app.audit(interaction.user, "Файл скачан", "`%s`" % norm(path))

        @files.command(name="stat", description="Размер и дата файла или папки")
        async def f_stat(interaction: discord.Interaction, path: str):
            await interaction.response.defer(thinking=True)
            try:
                info = await app.sftp(lambda s: s.stat(path))
            except (SftpError, ConnectionError) as e:
                return await interaction.followup.send("SFTP: %s" % e)
            await interaction.followup.send("`%s`: %s, %s, изменён %s МСК" % (
                norm(path), "папка" if info["dir"] else "файл", human(info["size"]),
                fmt_dt(info["mtime"], app.cfg.tz_offset)))

        @files.command(name="put", description="Залить файл (старый сохраняется как .bak-<время>)")
        @app_commands.describe(path="куда: путь к файлу или к папке", file="файл")
        async def f_put(interaction: discord.Interaction, path: str, file: discord.Attachment):
            await interaction.response.defer(thinking=True)
            data = await file.read()
            target = norm(path)

            def work(s):
                try:
                    if s.stat(target)["dir"]:
                        dest = target + "/" + file.filename
                    else:
                        dest = target
                except SftpError:
                    dest = target + "/" + file.filename if path.endswith("/") else target
                bak, size = s.write(dest, data)
                return dest, bak, size
            try:
                dest, bak, size = await app.sftp(work)
            except (SftpError, ConnectionError) as e:
                return await interaction.followup.send("SFTP: %s" % e)
            note = (", старый сохранён как `%s`" % bak) if bak else ""
            await interaction.followup.send("Залит `%s`, %s%s." % (dest, human(size), note))
            await app.audit(interaction.user, "Файл залит", "`%s` (%s)%s" % (dest, human(size), note), AMBER)

        @files.command(name="mkdir", description="Создать папку")
        async def f_mkdir(interaction: discord.Interaction, path: str):
            await interaction.response.defer(thinking=True)
            try:
                await app.sftp(lambda s: s.mkdir(path))
            except (SftpError, ConnectionError, OSError) as e:
                return await interaction.followup.send("SFTP: %s" % e)
            await interaction.followup.send("Создана `%s`." % norm(path))
            await app.audit(interaction.user, "Папка создана", "`%s`" % norm(path))

        @files.command(name="mv", description="Переименовать или перенести (папки убирать в old/)")
        @app_commands.describe(src="что", dst="куда")
        async def f_mv(interaction: discord.Interaction, src: str, dst: str):
            await interaction.response.defer(thinking=True)
            try:
                await app.sftp(lambda s: s.rename(src, dst))
            except (SftpError, ConnectionError, OSError) as e:
                return await interaction.followup.send("SFTP: %s" % e)
            await interaction.followup.send("`%s` перенесён в `%s`." % (norm(src), norm(dst)))
            await app.audit(interaction.user, "Перенос", "`%s` -> `%s`" % (norm(src), norm(dst)), AMBER)

        @files.command(name="rm", description="Удалить файл (только файлы, с подтверждением)")
        async def f_rm(interaction: discord.Interaction, path: str):
            p = norm(path)

            async def do(i):
                try:
                    await app.sftp(lambda s: s.remove(p))
                except (SftpError, ConnectionError, OSError) as e:
                    return await i.followup.send("SFTP: %s" % e)
                await i.followup.send("Удалён `%s`." % p)
                await app.audit(i.user, "Файл удалён", "`%s`" % p, RED)
            await interaction.response.send_message("Удалить `%s` без возможности вернуть?" % p,
                                                    view=ConfirmView(app, do, label="Да, удалить"), ephemeral=True)

        tree.add_command(files, guild=g)

        config = app_commands.Group(name="config", description="server.properties")

        @config.command(name="show", description="Все параметры server.properties")
        @app_commands.describe(filter="показать только строки с этим текстом")
        async def c_show(interaction: discord.Interaction, filter: Optional[str] = None):
            await interaction.response.defer(thinking=True)
            try:
                _, text = await app.action_props()
            except (SftpError, ConnectionError) as e:
                return await interaction.followup.send("SFTP: %s" % e)
            if filter:
                text = "\n".join(l for l in text.splitlines() if filter.lower() in l.lower())
            parts = chunk_text(text or "(ничего)", 1800)
            await interaction.followup.send("server.properties:" + code(parts[0], "properties"))
            for p in parts[1:3]:
                await interaction.channel.send(code(p, "properties"))

        @config.command(name="get", description="Значение одного параметра")
        async def c_get(interaction: discord.Interaction, key: str):
            await interaction.response.defer(thinking=True)
            try:
                text, _ = await app.action_props()
            except (SftpError, ConnectionError) as e:
                return await interaction.followup.send("SFTP: %s" % e)
            v = props_get(text, key.strip())
            await interaction.followup.send("`%s` = `%s`" % (key.strip(), v) if v is not None else "`%s` нет в файле." % key)

        @config.command(name="set", description="Поменять параметр (копия .bak, вступит после рестарта)")
        async def c_set(interaction: discord.Interaction, key: str, value: str):
            key, value = key.strip(), value.strip()
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", key):
                return await interaction.response.send_message("Странное имя параметра.", ephemeral=True)
            await interaction.response.defer(thinking=True)

            def work(s):
                old_text = s.read_text("server.properties")
                old = props_get(old_text, key)
                new_text = props_set(old_text, key, value)
                bak, _ = s.write("server.properties", new_text.encode("utf-8"))
                check = props_get(s.read_text("server.properties"), key)
                return old, bak, check
            try:
                old, bak, check = await app.sftp(work)
            except (SftpError, ConnectionError) as e:
                return await interaction.followup.send("SFTP: %s" % e)
            if check != value:
                return await interaction.followup.send("Записал, но при перечитывании `%s` = `%s`. Проверь файл." % (key, check))
            await interaction.followup.send("`%s`: `%s` -> `%s`. Старый файл `%s`. Сервер прочитает при следующем "
                                            "запуске." % (key, old, value, bak))
            await app.audit(interaction.user, "server.properties изменён", "`%s`: `%s` -> `%s`" % (key, old, value), AMBER)

        tree.add_command(config, guild=g)

    async def slash_console(self, interaction, command):
        """Run a console command for a deferred interaction and post the result."""
        try:
            state, lines = await self.run_console(command, interaction.user)
            text = self.result_text(command, state, lines)
            mark = "✅" if state.get("done_at") and state.get("ok") else ("⚠️" if state.get("done_at") else "❌")
        except LinkGateError as e:
            text, state, mark = "LinkGate: %s" % e, {}, "❌"
        await interaction.followup.send(text[:2000])
        await self.audit(interaction.user, "Команда консоли", "`%s` #%s %s" % (command[:300], state.get("id", "?"), mark))


class Tree(app_commands.CommandTree):
    def __init__(self, client, app):
        super().__init__(client)
        self.app = app

    async def interaction_check(self, interaction):
        if self.app.allowed(interaction.user.id):
            return True
        await interaction.response.send_message("Нет доступа.", ephemeral=True)
        await self.app.audit(interaction.user, "Отказано: команда", str(interaction.command.qualified_name
                                                                         if interaction.command else "?"), RED)
        return False

    async def on_error(self, interaction, error):
        log.exception("command failed", exc_info=error)
        text = "Ошибка: %s" % str(error)[:300]
        try:
            if interaction.response.is_done():
                await interaction.followup.send(text, ephemeral=True)
            else:
                await interaction.response.send_message(text, ephemeral=True)
        except discord.HTTPException:
            pass


class ConfirmView(discord.ui.View):
    """Two buttons; on yes, the message is edited and `action(interaction)` runs with a deferred response."""

    def __init__(self, app, action, label="Да"):
        super().__init__(timeout=120)
        self.app = app
        self.action = action
        self.yes.label = label

    async def interaction_check(self, interaction):
        if self.app.allowed(interaction.user.id):
            return True
        await interaction.response.send_message("Нет доступа.", ephemeral=True)
        return False

    @discord.ui.button(label="Да", style=discord.ButtonStyle.danger)
    async def yes(self, interaction, button):
        await interaction.response.edit_message(content="Выполняю...", view=None)
        await self.action(interaction)

    @discord.ui.button(label="Отмена", style=discord.ButtonStyle.secondary)
    async def no(self, interaction, button):
        await interaction.response.edit_message(content="Отменено.", view=None)


class CommandModal(discord.ui.Modal, title="Команда консоли"):
    command = discord.ui.TextInput(label="Команда без /", placeholder="list", max_length=500)

    def __init__(self, app):
        super().__init__()
        self.app = app

    async def on_submit(self, interaction):
        command = str(self.command).strip().lstrip("/")
        if not command:
            return await interaction.response.send_message("Пустая команда.", ephemeral=True)
        if command.split()[0].lower() in CONFIRM_WORDS:
            return await interaction.response.send_message(
                "`%s` остановит сервер, а включить его снова можно только из панели хостинга. Точно?" % command,
                view=ConfirmView(self.app, lambda i: self.app.slash_console(i, command), label="Да, выполнить"),
                ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            state, lines = await self.app.run_console(command, interaction.user)
            text = self.app.result_text(command, state, lines)
            mark = "✅" if state.get("done_at") and state.get("ok") else ("⚠️" if state.get("done_at") else "❌")
        except LinkGateError as e:
            text, state, mark = "LinkGate: %s" % e, {}, "❌"
        await interaction.followup.send(text[:2000], ephemeral=True)
        await self.app.audit(interaction.user, "Команда консоли", "`%s` #%s %s" % (command[:300], state.get("id", "?"), mark))


class PanelView(discord.ui.View):
    def __init__(self, app):
        super().__init__(timeout=None)
        self.app = app
        feed = app.state.get("feed")
        self.feed.label = "Вывод консоли: вкл" if feed else "Вывод консоли: выкл"
        self.feed.style = discord.ButtonStyle.success if feed else discord.ButtonStyle.secondary

    async def interaction_check(self, interaction):
        if self.app.allowed(interaction.user.id):
            return True
        await interaction.response.send_message("Нет доступа.", ephemeral=True)
        await self.app.audit(interaction.user, "Отказано: кнопка", str(interaction.data.get("custom_id", "?")), RED)
        return False

    @discord.ui.button(label="Обновить", emoji="🔄", style=discord.ButtonStyle.primary, custom_id="vp:refresh", row=0)
    async def refresh(self, interaction, button):
        await interaction.response.defer()
        await self.app.refresh_panel()

    @discord.ui.button(label="Игроки", emoji="👥", style=discord.ButtonStyle.secondary, custom_id="vp:players", row=0)
    async def players(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.app.gather()
        await self.app.refresh_files_cache()
        await self.app.refresh_players()
        await interaction.followup.send(embed=self.app.players_embed(), ephemeral=True)

    @discord.ui.button(label="Плагины", emoji="🧩", style=discord.ButtonStyle.secondary, custom_id="vp:plugins", row=0)
    async def plugins(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            jars, text = await self.app.action_plugins()
        except (SftpError, ConnectionError) as e:
            return await interaction.followup.send("SFTP: %s" % e, ephemeral=True)
        await interaction.followup.send("plugins/: %d jar" % len(jars) + code(chunk_text(text, 1800)[0]), ephemeral=True)

    @discord.ui.button(label="Команда", emoji="⌨️", style=discord.ButtonStyle.success, custom_id="vp:cmd", row=0)
    async def cmd(self, interaction, button):
        await interaction.response.send_modal(CommandModal(self.app))

    @discord.ui.button(label="Лог", emoji="📜", style=discord.ButtonStyle.secondary, custom_id="vp:log", row=0)
    async def logbtn(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            f, n = await self.app.action_log(300)
        except LinkGateError as e:
            return await interaction.followup.send("LinkGate: %s" % e, ephemeral=True)
        await interaction.followup.send("Последние %d строк." % n, file=f, ephemeral=True)

    @discord.ui.button(label="Сохранить мир", emoji="💾", style=discord.ButtonStyle.secondary, custom_id="vp:save", row=1)
    async def save(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            state, lines = await self.app.run_console("save-all", interaction.user)
            text = self.app.result_text("save-all", state, lines)
        except LinkGateError as e:
            text = "LinkGate: %s" % e
        await interaction.followup.send(text[:2000], ephemeral=True)
        await self.app.audit(interaction.user, "Сохранение мира", "`save-all`")

    @discord.ui.button(label="Статистика", emoji="📈", style=discord.ButtonStyle.secondary, custom_id="vp:stats", row=1)
    async def stats(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            state, lines = await self.app.run_console("gc", interaction.user, tail=5.0)
            text = self.app.result_text("gc", state, lines)
        except LinkGateError as e:
            text = "LinkGate: %s" % e
        await interaction.followup.send(text[:2000], ephemeral=True)

    @discord.ui.button(label="server.properties", emoji="⚙️", style=discord.ButtonStyle.secondary, custom_id="vp:props", row=1)
    async def props(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            _, text = await self.app.action_props()
        except (SftpError, ConnectionError) as e:
            return await interaction.followup.send("SFTP: %s" % e, ephemeral=True)
        parts = chunk_text(text, 1800)
        await interaction.followup.send("server.properties (менять: `/config set`):" + code(parts[0], "properties"), ephemeral=True)
        for p in parts[1:3]:
            await interaction.followup.send(code(p, "properties"), ephemeral=True)

    @discord.ui.button(label="Файлы", emoji="📂", style=discord.ButtonStyle.secondary, custom_id="vp:files", row=1)
    async def files(self, interaction, button):
        await interaction.response.send_message(
            "Файлы сервера идут через команды в <#%s>:\n"
            "`/files ls <папка>`, `/files get <файл>`, `/files put <куда> <вложение>`, `/files stat`, "
            "`/files mkdir`, `/files mv <что> <куда>`, `/files rm <файл>` (с подтверждением).\n"
            "`/config show [фильтр]`, `/config get <ключ>`, `/config set <ключ> <значение>` для server.properties.\n"
            "Папки не удаляются, их переносят в `old/`. При заливке старый файл остаётся как `.bak-<время>`."
            % self.app.state.get("files_channel_id"), ephemeral=True)

    @discord.ui.button(label="Вывод консоли", custom_id="vp:feed", row=1)
    async def feed(self, interaction, button):
        new = not self.app.state.get("feed")
        self.app.state.update(feed=new)
        await interaction.response.edit_message(embed=self.app.panel_embed(), view=PanelView(self.app))
        await self.app.audit(interaction.user, "Вывод консоли %s" % ("включён" if new else "выключен"))


class PlayersView(discord.ui.View):
    def __init__(self, app):
        super().__init__(timeout=None)
        self.app = app

    async def interaction_check(self, interaction):
        if self.app.allowed(interaction.user.id):
            return True
        await interaction.response.send_message("Нет доступа.", ephemeral=True)
        return False

    @discord.ui.button(label="Обновить", emoji="🔄", style=discord.ButtonStyle.primary, custom_id="vp:players_refresh")
    async def refresh(self, interaction, button):
        await interaction.response.defer()
        await self.app.gather()
        await self.app.refresh_files_cache()
        await self.app.refresh_players()

    @discord.ui.button(label="list", emoji="📋", style=discord.ButtonStyle.secondary, custom_id="vp:players_list")
    async def list_cmd(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            state, lines = await self.app.run_console("list", interaction.user, tail=3.0)
            text = self.app.result_text("list", state, lines)
        except LinkGateError as e:
            text = "LinkGate: %s" % e
        await interaction.followup.send(text[:2000], ephemeral=True)
