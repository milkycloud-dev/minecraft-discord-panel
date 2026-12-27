> **Source-Available Engineering Portfolio (All Rights Reserved — View Only)**
>
> Author: **Sergi Marchenko** (`admin@milkydev.xyz`, `milkydev.xyz`, `milkycloud-dev`) | Rights Holder: **Inflexus.world / Sergi Marchenko**
>
> Public visibility on GitHub is strictly for technical portfolio review and public prior-art attribution and **is NOT a license**. Copying, compiling for deployment, running on third-party servers, commercial exploitation, redistribution, decompilation, or AI/LLM adaptation is strictly prohibited without prior written permission. See [`LICENSE-PROPRIETARY.md`](LICENSE-PROPRIETARY.md), [`NOTICE-PATCHES.md`](NOTICE-PATCHES.md), and the canonical legal registry & DMCA policy at **[https://inflexus.world/abuse](https://inflexus.world/abuse)** (`inflexus.mc@gmail.com`).

<p align="center"><img src="assets/logo.png" width="128" height="128" alt="Minecraft Discord Panel icon"></p>

<h1 align="center">Minecraft Discord Panel</h1>

<p align="center">A hosting-style control panel for a Paper or Purpur server that lives inside your Discord: live console with command input, server status, players, files and settings. Built for hosts that give you nothing but SFTP.</p>

<p align="center"><a href="https://github.com/milkycloud-dev/minecraft-discord-panel/actions/workflows/release.yml"><img src="https://github.com/milkycloud-dev/minecraft-discord-panel/actions/workflows/release.yml/badge.svg" alt="Release"></a> <a href="https://github.com/milkycloud-dev/minecraft-discord-panel/actions/workflows/ci.yml"><img src="https://github.com/milkycloud-dev/minecraft-discord-panel/actions/workflows/ci.yml/badge.svg" alt="CI"></a></p>

<p align="center"><a href="#english">English</a> | <a href="#русский">Русский</a></p>

<a id="english"></a>

## English

### Why this exists

Our survival server runs on a budget game hosting. The hosting has a decent web panel, but it only works when you are at a computer, logged in, with the tab open. Everything else about the server already lives in Discord: the staff, the players, the alerts. So every time something went wrong at night, the routine was the same: find a laptop, log into the panel, scroll a console that renders ten lines per screen on a phone, type a command, wait.

This bot turns that around. It builds a private category in your Discord server and keeps it in sync with the game server: the console scrolls by on its own, you type a command right into the channel and get a reaction when it ran, the panel message tells you whether the server is up, who is online and what the TPS is, and the file commands let you fix a config without opening an SFTP client. It works on a phone, it works at 3 am, and nobody who is not on the access list even sees the category.

It does not pretend to be more than it is. The hosting still owns the restart button and the hardware metrics. Everything the server itself can tell you or do for you, the panel gives you in Discord.

### What you get

The bot creates one category with five channels. Only the guild owner, the user ids you list and the bot can see it.

| Channel | What happens there |
|---|---|
| `панель` | One message, refreshed every minute: 🟢 or 🔴 with the latency of a real server list ping, players online with names, TPS, uptime since the last `Done (…)!` line, core version, address, LinkGate switches. Ten buttons below it. |
| `консоль` | The full server log, posted in batches of 10 lines as Discord subtext through a channel webhook named "Консоль". Small text means a phone screen shows several times more than a code block would. WARN lines get a 🟡, ERROR lines a 🔴. Anything you type into this channel runs as a console command: ⏳ while it waits, ✅ when it ran, ⚠️ when the server reported an error, ❌ when the server did not pick it up within 30 seconds. |
| `игроки` | Online list, operators, whitelist and bans from the vanilla json files, re-read every 10 minutes and on demand. |
| `файлы` | Home of `/files` and `/config`; results stay in the channel as a record. |
| `журнал` | Who pressed what, which commands were sent, and every refused attempt by someone without access. |

Buttons on the panel: refresh, players, plugins (jar list with sizes and dates), command prompt (a modal), log (last 300 lines as a file), save world (`save-all`), statistics (`gc` from EssentialsX: uptime, TPS, memory, chunks and entities per world), `server.properties`, file help, and a switch that silences the console feed when the log gets noisy.

Slash commands, all guild-scoped:

| Command | What it does |
|---|---|
| `/cmd <command>` | Run a console command and show the lines that followed. |
| `/log [lines]` | Last 10 to 2000 lines as a text file. |
| `/status`, `/players` | The two summaries on demand, visible only to you. |
| `/player <action> <nick> [reason]` | kick, ban, unban, mute, unmute, op, deop, whitelist add, whitelist remove. `ban` and `deop` ask for confirmation. |
| `/plugins` | Jar files in `plugins/`. |
| `/files ls / get / stat / put / mkdir / mv / rm` | Browse, download (up to 8 MiB), upload with an attachment, rename, delete. Uploads keep the old file as `.bak-<time>`. Folders are never deleted, the convention is to move them to `old/`. `rm` asks for confirmation. |
| `/config show [filter] / get <key> / set <key> <value>` | `server.properties`. `set` keeps a `.bak`, writes, reads the file back and checks the value. |

`stop`, `restart` and `shutdown` always ask for a second click, because on most hostings the only way to start the server again is the hosting panel.

### How it works

```
Discord ◄──gateway──► panel bot (Docker) ──HTTP──► LinkGate backend ◄──poll every 2 s──► LinkGate plugin on the server
                                        ──SFTP──► game server files
                                        ──ping──► game port (server list ping)
```

The game hosting gives no shell, so the console goes through LinkGate, our Paper plugin with a small backend (account confirmation through Telegram or Discord, session protection and this remote console; a public release is being prepared). The plugin polls its backend every two seconds for queued commands, runs them as the console and streams the server log back. The panel bot talks to that backend: it reads new log lines, queues commands, and reads the status the plugin pushes every 30 seconds (online count, names, TPS, feature switches).

Files are plain SFTP. Every operation opens a fresh connection, because budget hostings drop idle sessions and sometimes hang a handshake; the bot retries three times.

Server reachability is a real server list ping to the address your players use, the same request the multiplayer screen makes. If the hosting puts HAProxy with proxy-protocol in front of the game port, the raw ip:port will not answer a plain ping; use the domain.

State (channel ids, message ids, the position in the log, the webhook) lives in `/data/state.json` on a Docker volume, so the bot survives restarts without creating a second set of channels or replaying the log.

### What the panel needs from the backend

If you do not run LinkGate, you can point the panel at anything that answers these four routes with `Authorization: Bearer <LINKGATE_CONSOLE_SECRET>`:

| Route | Answer |
|---|---|
| `GET /console/log?after=N&limit=M` | `{"lines": [{"id", "at", "line"}]}` with lines after id N; `after=-1` means the last M |
| `POST /console/send` `{"cmd", "by"}` | `{"id"}` |
| `GET /console/cmd?id=N` | `{"id", "done_at", "ok", "result"}` |
| `GET /console/status` | `{"online", "max", "tps", "players": [], "waiting": [], "verification", "session", "console", "authme", "version", "received_at", "age"}`; may return 404 or `{}` if you have no status |

### Requirements

- A Paper or Purpur server with the LinkGate plugin and its backend reachable over HTTPS, `remote-console.enabled: true` in the plugin and `CONSOLE_SECRET` set in the backend (backend 1.1.1 or newer for the status route).
- SFTP access to the server files. Any hosting panel built on Pterodactyl has it.
- A Discord application with a bot. The bot must be a member of your server.
- A Linux box with Docker to run the container. 192 MB of memory is plenty. It opens no ports.
- Optional for the statistics button: EssentialsX on the server (`gc`).

The interface of the bot is in Russian. Everything else, this README included, is in both languages.

### Setup, step by step

1. **Discord application.** Open the [Developer Portal](https://discord.com/developers/applications), create an application, add a bot, copy the token. On the Bot page turn on **Message Content Intent**; without it the bot cannot read what you type into the console channel. Invite the bot with the `bot` and `applications.commands` scopes and these permissions: View Channels, Manage Channels, Manage Webhooks, Send Messages, Manage Messages, Embed Links, Attach Files, Add Reactions, Read Message History, Use Application Commands. As one link:

   ```
   https://discord.com/oauth2/authorize?client_id=YOUR_APP_ID&scope=bot%20applications.commands&permissions=2684480592
   ```

2. **Who gets access.** The guild owner always does. Add other staff by Discord user id in `ADMIN_IDS`, comma separated. Everyone else cannot see the category and gets "Нет доступа" on anything they manage to click; the attempt lands in the journal.

3. **LinkGate.** In the backend's environment set `CONSOLE_SECRET` to a long random string (24 characters minimum). In the plugin's `config.yml` set `remote-console.enabled: true` and reload the plugin. Check with `curl -H "Authorization: Bearer <secret>" https://your-backend/console/log?after=-1&limit=3`: you should see the last three log lines.

4. **SFTP.** Take the host, port, user and password from your hosting panel. The bot reads `ops.json`, `whitelist.json`, `banned-*.json` and `server.properties` from the server root and uses the same root for `/files`.

5. **Configuration.** Copy `.env.example` to `.env` and fill it in. `SERVER_NAME` is the title of the panel message, `PANEL_CATEGORY` the name of the Discord category, `GAME_HOST`/`GAME_PORT` the address your players use. Leave `GAME_HOST` empty if you cannot ping the server from where the bot runs; the panel then judges the server by the age of the plugin status instead.

6. **Run.**

   ```bash
   docker compose up -d --build
   docker compose logs -f
   ```

   Within a few seconds the log shows `synced 8 commands` and `ready: guild=…`. In Discord the category appears with its five channels, the panel message and the players message; the journal gets a "Панель запущена" entry and the console starts scrolling.

7. **Update.** `git pull && docker compose up -d --build`, or switch `compose.yml` to the published image `ghcr.io/milkycloud-dev/minecraft-discord-panel:latest` and pull it. The state volume is kept, nothing is created twice.

Without Docker: Python 3.12, `pip install -r requirements.txt`, export the variables from `.env.example` plus `DATA_DIR=./data`, then `python -m panel`.

### Settings

| Variable | Default | Meaning |
|---|---|---|
| `DISCORD_BOT_TOKEN`, `DISCORD_GUILD_ID` | required | the bot and the server |
| `ADMIN_IDS` | empty | extra user ids with access |
| `LINKGATE_URL`, `LINKGATE_CONSOLE_SECRET` | required | the backend and its console secret |
| `SFTP_HOST`, `SFTP_PORT`, `SFTP_USER`, `SFTP_PASSWORD` | required, port 7477 | server files |
| `SERVER_NAME` | `Minecraft` | title of the panel and the console webhook |
| `PANEL_CATEGORY` | `🕹 Панель сервера` | category name |
| `GAME_HOST`, `GAME_PORT` | empty, 25565 | address for the server list ping; empty disables pings |
| `GAME_DIRECT` | empty | extra address shown in the panel |
| `CONSOLE_BATCH` | 10 | log lines per Discord message, 1 to 40 |
| `CONSOLE_FLUSH_SEC` | 8 | seconds of quiet before a partial batch is sent |
| `CONSOLE_STYLE` | `small` | `small`: subtext through a webhook; `ansi`: a code block posted by the bot with WARN in yellow and ERROR in red |
| `TZ_OFFSET_HOURS` | 3 | timezone of the times shown |
| `DATA_DIR` | `/data` | where `state.json` and the heartbeat file live |

### Limits and honesty

- No start, restart or stop buttons. The hosting does not expose them, and `stop` through the console is a one-way trip on most hostings. Typing `stop` still works, after a confirmation.
- No CPU, container memory, traffic or disk graphs: those are the hosting's internal metrics. TPS and JVM memory come from the statistics button.
- No backups, ports, firewall, domains or scheduler.
- Log lines longer than 300 characters are cut in the channel; the full lines are in the file from the log button.
- Discord lets roughly five messages per five seconds into a channel. A server start produces hundreds of lines; the console catches up within a minute or two and loses nothing.
- If the bot was down for a while and more than 300 lines piled up, it posts a note and continues from the last 50 instead of flooding the channel.

### Releases

A tag `v*` runs the tests, publishes the image `ghcr.io/milkycloud-dev/minecraft-discord-panel:<version>` and creates a GitHub release with the notes from [CHANGELOG.md](CHANGELOG.md).

### License

Proprietary, all rights reserved. Running the official releases and images on servers you operate is allowed; see [LICENSE](LICENSE) for the full terms.

<a id="русский"></a>

## Русский

### Зачем это

Наш выживательный сервер стоит на недорогом игровом хостинге. Панель у хостинга приличная, но она живёт в браузере: нужен компьютер, вход в аккаунт и открытая вкладка. А всё остальное вокруг сервера давно в Discord: администрация, игроки, оповещения. Поэтому каждый ночной инцидент выглядел одинаково: найти ноутбук, зайти в панель, листать консоль, в которую на телефоне помещается десять строк, набрать команду, ждать.

Этот бот переворачивает картину. Он создаёт в вашем Discord-сервере закрытую категорию и держит её синхронной с игровым сервером: консоль листается сама, команду пишешь прямо в канал и получаешь реакцию, когда она выполнилась, сообщение панели показывает, жив ли сервер, кто онлайн и какой TPS, а файловые команды позволяют поправить конфиг, не открывая SFTP-клиент. Работает с телефона, работает в три часа ночи, и те, кого нет в списке доступа, категорию даже не видят.

Бот не притворяется большим, чем он есть. Кнопка перезапуска и метрики железа остаются у хостинга. Всё, что сервер сам способен рассказать или сделать, панель отдаёт в Discord.

### Что получается

Бот создаёт одну категорию с пятью каналами. Её видят только владелец сервера, перечисленные id пользователей и сам бот.

| Канал | Что там происходит |
|---|---|
| `панель` | Одно сообщение, обновляется раз в минуту: 🟢 или 🔴 с задержкой настоящего пинга списка серверов, игроки онлайн с никами, TPS, аптайм с последней строки `Done (…)!`, версия ядра, адрес, переключатели LinkGate. Под ним десять кнопок. |
| `консоль` | Полный лог сервера сборками по 10 строк мелким текстом (subtext) через вебхук канала от имени «Консоль». Мелкий текст на экране телефона вмещает в разы больше, чем блок кода. Строки WARN помечены 🟡, ERROR 🔴. Всё, что вы пишете в этот канал, выполняется как команда консоли: ⏳ пока ждёт, ✅ выполнена, ⚠️ сервер вернул ошибку, ❌ сервер не забрал за 30 секунд. |
| `игроки` | Онлайн, операторы, белый список и баны из ванильных json-файлов, перечитываются раз в 10 минут и по кнопке. |
| `файлы` | Место для `/files` и `/config`; результаты остаются в канале как запись. |
| `журнал` | Кто что нажал, какие команды отправил и каждая попытка человека без доступа. |

Кнопки панели: обновить, игроки, плагины (список jar с размерами и датами), команда (окно ввода), лог (последние 300 строк файлом), сохранить мир (`save-all`), статистика (`gc` из EssentialsX: аптайм, TPS, память, чанки и сущности по мирам), `server.properties`, подсказка по файлам и переключатель, который глушит вывод консоли, когда лог шумит.

Slash-команды, все на уровне сервера:

| Команда | Что делает |
|---|---|
| `/cmd <команда>` | Выполнить команду консоли и показать строки, которые за ней последовали. |
| `/log [строк]` | Последние 10..2000 строк текстовым файлом. |
| `/status`, `/players` | Две сводки по запросу, видны только вам. |
| `/player <действие> <ник> [причина]` | kick, ban, unban, mute, unmute, op, deop, whitelist add, whitelist remove. `ban` и `deop` просят подтверждение. |
| `/plugins` | Jar-файлы в `plugins/`. |
| `/files ls / get / stat / put / mkdir / mv / rm` | Просмотр, скачивание (до 8 МиБ), заливка вложением, перенос, удаление. При заливке старый файл остаётся как `.bak-<время>`. Папки не удаляются, принято переносить их в `old/`. `rm` с подтверждением. |
| `/config show [фильтр] / get <ключ> / set <ключ> <значение>` | `server.properties`. `set` делает `.bak`, пишет, перечитывает файл и сверяет значение. |

`stop`, `restart` и `shutdown` всегда просят второй клик: на большинстве хостингов включить сервер обратно можно только из их панели.

### Как это устроено

```
Discord ◄──gateway──► бот панели (Docker) ──HTTP──► бэкенд LinkGate ◄──опрос раз в 2 с──► плагин LinkGate на сервере
                                          ──SFTP──► файлы игрового сервера
                                          ──ping──► игровой порт (server list ping)
```

Хостинг не даёт shell, поэтому консоль идёт через [LinkGate](https://github.com/milkycloud-dev/linkgate), плагин для Paper с небольшим бэкендом. Плагин раз в две секунды спрашивает у бэкенда очередь команд, выполняет их от имени консоли и отправляет лог сервера обратно. Бот панели общается с этим бэкендом: читает новые строки лога, ставит команды в очередь и забирает статус, который плагин шлёт каждые 30 секунд (онлайн, ники, TPS, переключатели).

Файлы идут по обычному SFTP. Каждая операция открывает новое соединение, потому что недорогие хостинги обрывают простаивающие сессии и иногда подвешивают рукопожатие; бот делает три попытки.

Доступность сервера проверяется настоящим пингом списка серверов по адресу, которым пользуются игроки, тем же запросом, что делает экран мультиплеера. Если хостинг ставит перед игровым портом HAProxy с proxy-protocol, голый ip:port на простой пинг не ответит; пингуйте домен.

Состояние (id каналов и сообщений, позиция в логе, вебхук) хранится в `/data/state.json` на томе Docker, поэтому бот переживает перезапуски, не создавая второй набор каналов и не повторяя лог.

### Что панели нужно от бэкенда

Если LinkGate у вас нет, панель можно направить на что угодно, отвечающее на четыре маршрута с заголовком `Authorization: Bearer <LINKGATE_CONSOLE_SECRET>`:

| Маршрут | Ответ |
|---|---|
| `GET /console/log?after=N&limit=M` | `{"lines": [{"id", "at", "line"}]}`, строки после id N; `after=-1` означает последние M |
| `POST /console/send` `{"cmd", "by"}` | `{"id"}` |
| `GET /console/cmd?id=N` | `{"id", "done_at", "ok", "result"}` |
| `GET /console/status` | `{"online", "max", "tps", "players": [], "waiting": [], "verification", "session", "console", "authme", "version", "received_at", "age"}`; можно отдавать 404 или `{}`, если статуса нет |

### Требования

- Сервер на Paper или Purpur с плагином LinkGate и его бэкендом, доступным по HTTPS, `remote-console.enabled: true` в плагине и `CONSOLE_SECRET` в бэкенде (бэкенд 1.1.1 или новее для маршрута статуса).
- SFTP-доступ к файлам сервера. Есть у любой панели на базе Pterodactyl.
- Приложение Discord с ботом. Бот должен состоять в вашем сервере.
- Linux-машина с Docker под контейнер. 192 МБ памяти с запасом. Порты наружу не открываются.
- Для кнопки статистики по желанию EssentialsX на сервере (`gc`).

Интерфейс бота на русском. Всё остальное, включая этот README, на двух языках.

### Настройка по шагам

1. **Приложение Discord.** Откройте [Developer Portal](https://discord.com/developers/applications), создайте приложение, добавьте бота, скопируйте токен. На странице Bot включите **Message Content Intent**; без него бот не прочитает то, что вы пишете в канал консоли. Пригласите бота со scope `bot` и `applications.commands` и правами: View Channels, Manage Channels, Manage Webhooks, Send Messages, Manage Messages, Embed Links, Attach Files, Add Reactions, Read Message History, Use Application Commands. Одной ссылкой:

   ```
   https://discord.com/oauth2/authorize?client_id=ВАШ_APP_ID&scope=bot%20applications.commands&permissions=2684480592
   ```

2. **Кому доступ.** Владельцу сервера всегда. Остальных добавляйте по id пользователя Discord в `ADMIN_IDS` через запятую. Все прочие категорию не видят и на любое нажатие получают «Нет доступа»; попытка попадает в журнал.

3. **LinkGate.** В окружении бэкенда задайте `CONSOLE_SECRET`, длинную случайную строку (не короче 24 знаков). В `config.yml` плагина поставьте `remote-console.enabled: true` и перезагрузите плагин. Проверка: `curl -H "Authorization: Bearer <секрет>" https://ваш-бэкенд/console/log?after=-1&limit=3` должен вернуть три последние строки лога.

4. **SFTP.** Хост, порт, пользователя и пароль возьмите в панели хостинга. Бот читает `ops.json`, `whitelist.json`, `banned-*.json` и `server.properties` из корня сервера, тот же корень используется в `/files`.

5. **Конфигурация.** Скопируйте `.env.example` в `.env` и заполните. `SERVER_NAME` станет заголовком панели, `PANEL_CATEGORY` именем категории в Discord, `GAME_HOST`/`GAME_PORT` адресом, по которому заходят игроки. Если пинговать сервер оттуда, где крутится бот, нельзя, оставьте `GAME_HOST` пустым: панель будет судить о сервере по возрасту статуса плагина.

6. **Запуск.**

   ```bash
   docker compose up -d --build
   docker compose logs -f
   ```

   Через несколько секунд в логе появятся `synced 8 commands` и `ready: guild=…`. В Discord возникнет категория с пятью каналами, сообщением панели и сообщением игроков, в журнале запись «Панель запущена», консоль начнёт листаться.

7. **Обновление.** `git pull && docker compose up -d --build`, либо переключите `compose.yml` на опубликованный образ `ghcr.io/milkycloud-dev/minecraft-discord-panel:latest` и обновите его. Том с состоянием сохраняется, ничего не создаётся дважды.

Без Docker: Python 3.12, `pip install -r requirements.txt`, переменные из `.env.example` плюс `DATA_DIR=./data`, затем `python -m panel`.

### Настройки

| Переменная | По умолчанию | Смысл |
|---|---|---|
| `DISCORD_BOT_TOKEN`, `DISCORD_GUILD_ID` | обязательны | бот и сервер |
| `ADMIN_IDS` | пусто | дополнительные id с доступом |
| `LINKGATE_URL`, `LINKGATE_CONSOLE_SECRET` | обязательны | бэкенд и его секрет консоли |
| `SFTP_HOST`, `SFTP_PORT`, `SFTP_USER`, `SFTP_PASSWORD` | обязательны, порт 7477 | файлы сервера |
| `SERVER_NAME` | `Minecraft` | заголовок панели и имя вебхука консоли |
| `PANEL_CATEGORY` | `🕹 Панель сервера` | имя категории |
| `GAME_HOST`, `GAME_PORT` | пусто, 25565 | адрес для пинга; пустой хост выключает пинг |
| `GAME_DIRECT` | пусто | дополнительный адрес в панели |
| `CONSOLE_BATCH` | 10 | строк лога в одном сообщении, от 1 до 40 |
| `CONSOLE_FLUSH_SEC` | 8 | секунд тишины до отправки неполной сборки |
| `CONSOLE_STYLE` | `small` | `small`: мелкий текст через вебхук; `ansi`: блок кода от имени бота, WARN жёлтым, ERROR красным |
| `TZ_OFFSET_HOURS` | 3 | часовой пояс показываемого времени |
| `DATA_DIR` | `/data` | где лежат `state.json` и файл heartbeat |

### Границы, честно

- Нет кнопок запуска, рестарта и остановки. Хостинг их наружу не отдаёт, а `stop` через консоль на большинстве хостингов билет в один конец. Набрать `stop` всё же можно, после подтверждения.
- Нет графиков CPU, памяти контейнера, трафика и диска: это внутренние метрики хостинга. TPS и память JVM даёт кнопка статистики.
- Нет бэкапов, портов, firewall, доменов и планировщика.
- Строки лога длиннее 300 знаков в канале обрезаются; полные есть в файле по кнопке лога.
- Discord пропускает примерно пять сообщений за пять секунд в канал. Старт сервера даёт сотни строк; консоль догоняет за минуту-две и ничего не теряет.
- Если бот лежал и накопилось больше 300 строк, он пишет об этом и продолжает с последних 50, а не заливает канал.

### Релизы

Тег `v*` прогоняет тесты, публикует образ `ghcr.io/milkycloud-dev/minecraft-discord-panel:<версия>` и создаёт релиз на GitHub с заметками из [CHANGELOG.md](CHANGELOG.md).

### Лицензия

Проприетарная, все права защищены. Запуск официальных релизов и образов на своих серверах разрешён; полные условия в [LICENSE](LICENSE).
