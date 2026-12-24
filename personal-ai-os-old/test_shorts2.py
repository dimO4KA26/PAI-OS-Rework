import yt_dlp

# Try with android client
ydl_opts = {
    "js_runtimes": {"deno": {"runtime": "/home/ubuntu/.deno/bin/deno"}},
    "quiet": True,
    "no_warnings": True,
    "cookiefile": "/opt/personal-ai-os/data/cookies/youtube.txt",
    "extractor_args": {"youtube": {"player_client": ["android"]}},
}

with yt_dlp.YoutubeDL(ydl_opts) as ydl:
    info = ydl.extract_info("https://youtube.com/shorts/3oG2zFVVaUs", download=False)
    print("Title:", info.get("title"))
    print("Formats:", len(info.get("formats", [])))
    for fmt in info.get("formats", [])[:5]:
        print(f"  {fmt.get('format_id')}: {fmt.get('ext')} {fmt.get('vcodec')}/{fmt.get('acodec')}")