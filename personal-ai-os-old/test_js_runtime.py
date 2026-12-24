import yt_dlp

# Test with correct format
opts = {
    "quiet": True,
    "no_warnings": True,
    "js_runtimes": {"deno": {"runtime": "/home/ubuntu/.deno/bin/deno"}},
}

with yt_dlp.YoutubeDL(opts) as ydl:
    print("JS runtimes:", ydl._js_runtimes)
    for name, runtime in ydl._js_runtimes.items():
        print(f"  {name}: {runtime}")
        if runtime and runtime.info:
            print(f"    info: {runtime.info}")
        elif runtime is None:
            print(f"    -> None (unsupported)")
        else:
            print(f"    -> No info")