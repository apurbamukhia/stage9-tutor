"""Build check: can this computer load the Qt interface library?

Run by build_windows.bat before the tests. Prints a plain explanation and exits 1 if not.
Standalone on purpose: it must work even when the app itself cannot start."""
import importlib.metadata as md
import os
import platform
import subprocess
import sys

WIN_BUILDS = [(22000, "Windows 11"), (19045, "Windows 10 22H2"), (19044, "Windows 10 21H2"), (19041, "Windows 10 2004"),
              (18362, "Windows 10 1903"), (17763, "Windows 10 1809"), (0, "an older Windows 10")]


def windows_name(build: int) -> str:
    return next(n for b, n in WIN_BUILDS if build >= b)


def main() -> int:
    test = subprocess.run([sys.executable, "-c", "import PySide6.QtWidgets, PySide6; print(PySide6.__version__)"],
                          capture_output=True, text=True)
    try:
        qt = md.version("PySide6-Essentials")
    except md.PackageNotFoundError:
        qt = "not installed"
    if test.returncode == 0:
        print(f"OK - Qt {test.stdout.strip()} loads on this computer.")
        return 0
    print("PROBLEM: the Qt interface library cannot be loaded on this computer, so the app could not run.")
    print("Error:", (test.stderr.strip().splitlines() or ["(no message)"])[-1])
    print()
    print(f"Python:  {sys.version.split()[0]} at {sys.base_prefix}")
    print(f"Qt:      PySide6-Essentials {qt}")
    if os.name == "nt":
        build = sys.getwindowsversion().build
        print(f"Windows: {windows_name(build)} (build {build}) - {platform.platform()}")
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetProcAddress.restype = ctypes.c_void_p
        k32.GetProcAddress.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        k32.LoadLibraryW.restype = ctypes.c_void_p
        checks = {"kernel32.dll": [b"SetThreadDescription"], "icuuc.dll": [b"ucnv_open", b"ucnv_toUnicode"],
                  "api-ms-win-core-synch-l1-2-0.dll": [b"WaitOnAddress"]}
        missing = []
        for dll, funcs in checks.items():
            h = k32.LoadLibraryW(dll)
            if not h:
                missing.append(f"{dll} (whole file)")
                continue
            missing += [f"{dll}!{f.decode()}" for f in funcs if not k32.GetProcAddress(h, f)]
        print("Windows functions Qt needs that are missing:", ", ".join(missing) or "none found")
        print()
        print("WHAT TO DO")
        step = 1
        if missing or build < 19041:
            print(f" {step}. Update Windows: Settings > Windows Update > Check for updates, install everything and restart.")
            step += 1
        print(f" {step}. Install the latest Microsoft Visual C++ Redistributable (x64): https://aka.ms/vc14/vc_redist.x64.exe")
        print(f" {step + 1}. Install the latest Python 3.12 or 3.13 from https://www.python.org/downloads/windows/")
        print(f" {step + 2}. Delete the .venv folder next to build_windows.bat, then run build_windows.bat again.")
    print()
    print("If it still fails, send build_log.txt - the lines above show exactly what is missing.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
