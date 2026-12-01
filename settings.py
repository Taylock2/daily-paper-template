"""Loads config.toml (personal settings) for build.py, editor.py, reading.py and rate.py.

Missing keys fall back to the defaults below, so an older or partial config.toml still works.
"""
import os
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_ROOT = os.path.dirname(HERE)  # relative paths in config.toml start from the folder above this repo

DEFAULTS = {
    "paper": {"title": "The Daily", "stand_title": "The Newsstand", "output_dir": "www/kindle", "daily_keep": 1, "seen_days": 90},
    "web": {"artifact_url": ""},
    "front_page": {"pieces": 4, "events": 5, "briefs": 3, "coming_up": 3},
    "editor": {"backend": "cli", "cli": "~/.local/bin/claude", "model": "", "api_model": "claude-opus-5-5",
               "api_effort": "medium", "secrets": "~/.config/kindle-paper/claude.env", "timeout_minutes": 15,
               "picks_max_age_hours": 4, "groups": {},
               "minutes": {"am": "40-50", "pm": "20-30", "special": "45-60"},
               "briefs": {"daily": "3 to 5", "special": "4 to 8"}},
    "reading_comfort": {"text_size": "medium", "line_spacing": 1.6, "paragraph_gap": "two-thirds",
                        "texture": "light", "nameplate": "blackletter"},
    "home": {"latitude": None, "longitude": None, "timezone": "UTC", "coming_up_days": 60,
             "calendars": {}},
    "classifieds": {"enabled": False, "look_back_days": 3, "most": 6, "always": [], "never": []},
    "reading": {"kindle_ssh": "", "stats_file": "", "stats_path": "/mnt/us/koreader/settings/statistics.sqlite3",
                "keep_days": 21, "summary_days": 5},
}


def _merge(base, over):
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def load(path=os.path.join(HERE, "config.toml")):
    try:
        with open(path, "rb") as f:
            return _merge(DEFAULTS, tomllib.load(f))
    except FileNotFoundError:
        return _merge(DEFAULTS, {})


def path(p):
    """A config path: ~ expanded, relative paths taken from HA's config folder."""
    p = os.path.expanduser(p)
    return p if os.path.isabs(p) else os.path.join(CONFIG_ROOT, p)


def load_secrets(file):
    """KEY=value lines (optionally 'export KEY=value'), into os.environ unless already set."""
    try:
        with open(path(file), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.removeprefix("export ").partition("=")
                os.environ.setdefault(key.strip(), value.strip().strip("'\""))
    except OSError:
        pass


CONFIG = load()
