"""Simple keyword Screen Time categorizer (no AI, no network)."""

from app.core.screentime import categorize_app, categorize_apps


def test_categorize_app_known_names():
    assert categorize_app("ChatGPT") == "ai"
    assert categorize_app("ChatGPT - 4o") == "ai"
    assert categorize_app("Claude") == "ai"
    assert categorize_app("Spotify") == "music"
    assert categorize_app("YouTube Music") == "music"
    assert categorize_app("YouTube") == "video"
    assert categorize_app("Netflix") == "video"
    assert categorize_app("Minecraft") == "games"
    assert categorize_app("Steam") == "games"
    assert categorize_app("Instagram") == "social"
    assert categorize_app("X") == "social"
    assert categorize_app("Telegram") == "communication"
    assert categorize_app("WhatsApp") == "communication"
    assert categorize_app("BBC News") == "news"
    assert categorize_app("Google Chrome") == "internet"
    assert categorize_app("Duolingo") == "education"
    assert categorize_app("Amazon") == "shopping"
    assert categorize_app("Revolut") == "finance"
    assert categorize_app("Strava") == "health"
    assert categorize_app("Notion") == "productivity"
    assert categorize_app("Visual Studio Code") == "work"
    assert categorize_app("Microsoft Word") == "work"
    assert categorize_app("Calculator") == "utilities"
    assert categorize_app("Some Mystery App") == "other"
    assert categorize_app("") == "other"
    assert categorize_app("   ") == "other"


def test_categorize_apps_returns_copies_with_category():
    apps = [
        {"name": "ChatGPT", "duration_seconds": 1035},
        {"name": "Unknown App", "duration_seconds": 12},
    ]
    result = categorize_apps(apps)
    assert result[0]["category"] == "ai"
    assert result[1]["category"] == "other"
    # Original entries stay untouched (no category written back).
    assert "category" not in apps[0]
    assert "category" not in apps[1]
