import yt_dlp

# Test with EJS enabled
ydl_opts = {
    "js_runtimes": {"deno": {"runtime": "/home/ubuntu/.deno/bin/deno"}},
    "quiet": True,
    "no_warnings": True,
    "extractor_args": {"youtube": {"player_client": ["web"]}},
    "enable_ejs": True,
}

with yt_dlp.YoutubeDL(ydl_opts) as ydl:
    info = ydl.extract_info("https://www.youtube.com/watch?v=dQw4w9WgXcQ", download=False)
    print("Title:", info.get("title"))
    print("Formats:", len(info.get("formats", [])))
    for fmt in info.get("formats", [])[:5]:
        print(f"  {fmt.get('format_id')}: {fmt.get('ext')} {fmt.get('vcodec')}/{fmt.get('acodec')}")