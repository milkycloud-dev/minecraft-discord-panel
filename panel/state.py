"""Small JSON state on the data volume: channel and message ids, feed position, switches."""
import json
import os
import threading

DEFAULTS = {
    "category_id": None,
    "panel_channel_id": None,
    "console_channel_id": None,
    "players_channel_id": None,
    "files_channel_id": None,
    "log_channel_id": None,
    "panel_message_id": None,
    "players_message_id": None,
    "console_webhook_url": None,  # webhook of the console channel; small text goes through it
    "last_log_id": None,      # id of the last LinkGate log line already handled
    "feed": True,             # False: console lines are tracked but not posted
    "started_at": None,       # unix time of the last "Done (…)!" line seen
    "stopped_at": None,       # unix time of the last "Stopping server" line seen
}


class State:
    def __init__(self, path, defaults=None):
        self.path = path
        self._lock = threading.Lock()
        self._data = dict(DEFAULTS)
        self._data.update(defaults or {})
        try:
            with open(path, encoding="utf-8") as f:
                self._data.update(json.load(f))
        except FileNotFoundError:
            pass

    def get(self, key, default=None):
        with self._lock:
            return self._data.get(key, default)

    def update(self, **kwargs):
        with self._lock:
            self._data.update(kwargs)
            self._save()

    def _save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)
