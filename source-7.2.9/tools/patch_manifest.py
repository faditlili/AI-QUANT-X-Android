import zipfile,struct,shutil
src=zipfile.ZipFile('unsigned.apk'); out=zipfile.ZipFile('patched.apk','w')
for i in src.infolist():
    d=src.read(i)
    if i.filename=='AndroidManifest.xml':
        # typed value: size=8, res0=0, type=0x11 (hex int), data
        old=struct.pack('<HBBI',8,0,0x11,0x1C8); assert d.count(old)==1,d.count(old)
        d=d.replace(old,struct.pack('<HBBI',8,0,0x11,0x40000000))
    out.writestr(i,d,compress_type=i.compress_type)
out.close()
