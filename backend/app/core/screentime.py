"""Simple keyword-based Screen Time app categorizer (no AI, no network).

The rules are deliberately boring: lowercase substring matching over a
fixed, ordered rule list. The first matching category wins, so broad or
ambiguous keywords ("chat", "book") are checked after specific ones
("chatgpt", "facebook").
"""

from __future__ import annotations

CATEGORY_OTHER = "other"

# Ordered rule list: first match wins.
_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "ai",
        (
            "chatgpt",
            "chat gpt",
            "claude",
            "copilot",
            "perplexity",
            "deepseek",
            "midjourney",
            "gemini",
        ),
    ),
    (
        "music",
        (
            "youtube music",
            "apple music",
            "yandex music",
            "spotify",
            "soundcloud",
            "shazam",
            "tidal",
            "pandora",
            "music",
        ),
    ),
    (
        "video",
        (
            "youtube",
            "netflix",
            "disney",
            "hulu",
            "twitch",
            "prime video",
            "kinopoisk",
            "vlc",
            "kodi",
            "video",
            "cinema",
        ),
    ),
    (
        "games",
        (
            "steam",
            "epic games",
            "minecraft",
            "roblox",
            "among us",
            "candy crush",
            "clash of",
            "playstation",
            "xbox",
            "nintendo",
            "game",
        ),
    ),
    (
        "social",
        (
            "instagram",
            "tiktok",
            "facebook",
            "twitter",
            "reddit",
            "linkedin",
            "pinterest",
            "snapchat",
            "threads",
            "mastodon",
            "bluesky",
        ),
    ),
    (
        "communication",
        (
            "telegram",
            "whatsapp",
            "imessage",
            "messages",
            "discord",
            "signal",
            "viber",
            "skype",
            "zoom",
            "slack",
            "teams",
            "messenger",
            "outlook",
            "gmail",
            "mail",
            "chat",
        ),
    ),
    (
        "news",
        (
            "news",
            "bbc",
            "cnn",
            "reuters",
            "guardian",
            "meduza",
            "новости",
            "rss",
        ),
    ),
    (
        "internet",
        (
            "chrome",
            "safari",
            "firefox",
            "opera",
            "brave",
            "vivaldi",
            "browser",
            "edge",
        ),
    ),
    (
        "education",
        (
            "duolingo",
            "coursera",
            "udemy",
            "skillshare",
            "wikipedia",
            "kindle",
            "quizlet",
            "edx",
        ),
    ),
    (
        "shopping",
        (
            "amazon",
            "ozon",
            "wildberries",
            "aliexpress",
            "ebay",
            "etsy",
            "lamoda",
            "rozetka",
            "emag",
            "shop",
            "store",
        ),
    ),
    (
        "finance",
        (
            "revolut",
            "monobank",
            "paypal",
            "wallet",
            "crypto",
            "coinbase",
            "trading",
            "broker",
            "bank",
        ),
    ),
    (
        "health",
        (
            "fitness",
            "strava",
            "workout",
            "myfitnesspal",
            "headspace",
            "sleep",
            "nike training",
            "meditate",
            "health",
        ),
    ),
    (
        "productivity",
        (
            "notion",
            "todoist",
            "trello",
            "obsidian",
            "evernote",
            "onenote",
            "reminders",
            "calendar",
            "notes",
            "todo",
            "asana",
            "clickup",
        ),
    ),
    (
        "work",
        (
            "visual studio code",
            "vscode",
            "visual studio",
            "powerpoint",
            "word",
            "excel",
            "intellij",
            "pycharm",
            "terminal",
            "powershell",
            "docker",
            "postman",
            "github",
            "gitlab",
            "figma",
            "blender",
            "office",
            "code",
        ),
    ),
    (
        "utilities",
        (
            "settings",
            "calculator",
            "explorer",
            "finder",
            "camera",
            "weather",
            "clock",
            "files",
            "system",
        ),
    ),
)

# Exact names that cannot be matched by substring safely ("x" would hit
# everything).
_EXACT: dict[str, str] = {
    "x": "social",
    "ig": "social",
    "vk": "social",
}


def categorize_app(name: str) -> str:
    """Return a category for one app name; ``other`` when nothing matches."""
    cleaned = (name or "").strip().lower()
    if not cleaned:
        return CATEGORY_OTHER
    exact = _EXACT.get(cleaned)
    if exact:
        return exact
    for category, keywords in _RULES:
        if any(keyword in cleaned for keyword in keywords):
            return category
    return CATEGORY_OTHER


def categorize_apps(apps: list[dict]) -> list[dict]:
    """Return copies of app entries with a ``category`` field added.

    Input entries keep at least ``name`` and ``duration_seconds``; the
    original list is never mutated.
    """
    categorized: list[dict] = []
    for app in apps:
        entry = dict(app)
        entry["category"] = categorize_app(str(entry.get("name", "")))
        categorized.append(entry)
    return categorized
