import yt_dlp_ejs
import inspect

# Check what's in the module
print("Module attributes:", dir(yt_dlp_ejs))
print()

# Check if there's an integration function
for name in dir(yt_dlp_ejs):
    obj = getattr(yt_dlp_ejs, name)
    if callable(obj):
        print(f"Function: {name}")
        try:
            sig = inspect.signature(obj)
            print(f"  Signature: {sig}")
        except:
            pass