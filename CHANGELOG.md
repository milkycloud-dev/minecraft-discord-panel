# Changelog

## 1.0.0 (2026-10-12)

First release.

- Private Discord category with five channels: panel, console, players, files, journal.
- Panel message refreshed every minute: reachability and latency from a server list ping, online players, TPS, uptime, core version, LinkGate switches. Buttons for refresh, players, plugins, a command prompt, log download, world save, `gc` statistics, `server.properties`, file help and a console feed switch.
- Full console feed in batches of 10 lines as Discord subtext through a channel webhook, so a phone screen shows several times more of the log than a code block would. WARN and ERROR lines marked with a coloured dot. Code block mode kept as an option.
- Messages typed into the console channel run as console commands with a reaction showing the outcome. `stop`, `restart` and `shutdown` ask for confirmation.
- Players message: online list, operators, whitelist, bans from the vanilla json files.
- Slash commands: `/cmd`, `/log`, `/status`, `/players`, `/player`, `/plugins`, `/files` (ls, get, stat, put, mkdir, mv, rm), `/config` (show, get, set).
- Every action and every refused attempt written to the journal channel.
- Docker image, compose file, GitHub Actions for tests, releases and an optional SSH deploy.
