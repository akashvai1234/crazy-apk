[app]

# ---- অ্যাপের পরিচয় ----
title = Crazy
package.name = crazyagent
package.domain = org.crazy
version = 1.0.0

# ---- সোর্স ----
source.dir = .
source.include_exts = py,png,jpg,kv,atlas,ttf,json
source.exclude_dirs = bin,.buildozer,.github,__pycache__,venv

# ---- Python লাইব্রেরি ----
# requests-এর নির্ভরতাগুলো (urllib3, idna, certifi, charset-normalizer) আলাদা করে দেওয়া হলো,
# নইলে অ্যাপ চালু হওয়ার সময় ImportError আসতে পারে।
requirements = python3,kivy==2.3.0,requests,urllib3,idna,certifi,charset-normalizer,pillow

# ---- UI ----
orientation = portrait
fullscreen = 0

# ---- Android ----
android.permissions = INTERNET,WAKE_LOCK
android.api = 33
android.minapi = 24
android.ndk = 25b
android.archs = arm64-v8a
android.accept_sdk_license = True
android.allow_backup = False
android.debug_artifact = apk

[buildozer]
log_level = 2
warn_on_root = 1
