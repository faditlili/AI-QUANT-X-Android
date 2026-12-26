#!/usr/bin/env python3
"""Idempotently enforce the declared specialUse FGS type in rebuilt APK."""
import struct
import zipfile

old = struct.pack("<HBBI", 8, 0, 0x11, 0x1C8)
new = struct.pack("<HBBI", 8, 0, 0x11, 0x40000000)
with zipfile.ZipFile("unsigned.apk", "r") as src, zipfile.ZipFile("patched.apk", "w") as out:
    for item in src.infolist():
        data = src.read(item.filename)
        if item.filename == "AndroidManifest.xml":
            old_count = data.count(old)
            new_count = data.count(new)
            if old_count == 1 and new_count == 0:
                data = data.replace(old, new)
            elif old_count == 0 and new_count == 1:
                pass
            else:
                raise SystemExit(f"Unexpected foregroundServiceType encoding: old={old_count}, new={new_count}")
        out.writestr(item, data, compress_type=item.compress_type)
