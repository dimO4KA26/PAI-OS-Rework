import yt_dlp

# Test with deno - list all formats
ydl_opts = {
    "js_runtimes": {"deno": {"runtime": "/home/ubuntu/.deno/bin/deno"}},
    "quiet": True,
    "no_warnings": True,
    "extractor_args": {"youtube": {"player_client": ["web"]}},
    "listformats": True,
}

with yt_dlp.YoutubeDL(ydl_opts) as ydl:
    ydl.extract_info("https://www.youtube.com/watch?v=dQw4w9WgXcQ", download=False)