import yt_dlp
import yt_dlp_ejs
print("yt-dlp-ejs:", yt_dlp_ejs._version)
ydl = yt_dlp.YoutubeDL({"js_runtimes": {"deno": {"runtime": "/home/ubuntu/.deno/bin/deno"}}, "quiet": True})
print("EJS enabled:", ydl.params.get("enable_ejs", "not set"))