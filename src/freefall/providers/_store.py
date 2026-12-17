"""Discover only the registered OpenAI Codex package for the current user."""

import ctypes
from pathlib import Path


def store_codex() -> str | None:
    kernel = ctypes.WinDLL("kernel32")
    family = "OpenAI.Codex_2p2nqsd0c76g0"
    count, length = ctypes.c_uint(), ctypes.c_uint()
    ref = ctypes.byref
    packages = kernel.GetPackagesByPackageFamily
    if packages(family, ref(count), None, ref(length), None) != 122:  # ERROR_INSUFFICIENT_BUFFER
        return None
    names = (ctypes.c_wchar_p * count.value)()
    text = ctypes.create_unicode_buffer(length.value)
    if packages(family, ref(count), names, ref(length), text):
        return None
    for name in names:
        if not name or not name.startswith("OpenAI.Codex_") or not name.endswith("__2p2nqsd0c76g0"):
            continue
        size = ctypes.c_uint(32768)
        folder = ctypes.create_unicode_buffer(size.value)
        if kernel.GetPackagePathByFullName(name, ref(size), folder):
            continue
        root = Path(folder.value)
        path = root / "app" / "resources" / "codex.exe"
        try:
            if (
                root.name == name
                and root.parent.name == "WindowsApps"
                and root.parent.parent.name == "Program Files"
                and path.resolve(strict=True) == path
                and path.is_file()
            ):
                return str(path)
        except OSError:
            continue
    return None
