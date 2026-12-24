import yt_dlp
print("yt-dlp version:", yt_dlp.version.__version__)
ydl = yt_dlp.YoutubeDL({"js_runtimes": {"deno": {"runtime": "/home/ubuntu/.deno/bin/deno"}}, "quiet": True, "no_warnings": True})
print("JS runtimes:", ydl.params.get("js_runtimes"))