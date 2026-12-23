"""Kitewake release version and Windows Explorer metadata."""

import sys
from pathlib import Path

VERSION = "0.9.5"

if getattr(sys, "frozen", False):
    import win32api

    info = win32api.GetFileVersionInfo(sys.executable, "\\")
    ms, ls = info["ProductVersionMS"], info["ProductVersionLS"]
    VERSION = f"{ms >> 16}.{ms & 65535}.{ls >> 16}"


def write_version(path, version):
    parts = tuple(int(n) for n in version.split("."))
    if len(parts) != 3 or any(n < 0 or n > 65535 for n in parts):
        raise ValueError("Expected a three-part release version")
    numbers = parts + (0,)
    path.write_text(
        f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=63, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0,0)),
  kids=[
    StringFileInfo([StringTable('040904B0',[
      StringStruct('CompanyName', 'Kitewake contributors'),
      StringStruct('FileDescription', 'Kitewake for Windows'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', 'Kitewake'),
      StringStruct('LegalCopyright', 'Based on Freefall. Copyright (c) 2026 Freefall contributors. MIT License.'),
      StringStruct('OriginalFilename', 'Kitewake.exe'),
      StringStruct('ProductName', 'Kitewake'),
      StringStruct('ProductVersion', '{version}')
    ])]),
    VarFileInfo([VarStruct('Translation',[1033,1200])])
  ]
)""",
        encoding="utf8",
    )


if __name__ == "__main__":
    if len(sys.argv) == 1:
        print(VERSION)
    else:
        write_version(Path(sys.argv[1]), sys.argv[2])
