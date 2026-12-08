"""Build dist/SteamSwitcher.exe (one file, no console).   py -3 build.py

Needs:  py -3 -m pip install -r requirements.txt pyinstaller
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))

subprocess.run([
    sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
    "--name", "SteamSwitcher",
    "--icon", os.path.join(ROOT, "assets", "icon.ico"),
    "--add-data", f"{os.path.join(ROOT, 'ui')}{os.pathsep}ui",
    "--add-data", f"{os.path.join(ROOT, 'assets', 'icon.png')}{os.pathsep}assets",
    "--add-data", f"{os.path.join(ROOT, 'assets', 'icon.ico')}{os.pathsep}assets",
    "--add-data", f"{os.path.join(ROOT, 'backgrounds')}{os.pathsep}backgrounds",
    "--exclude-module", "tkinter", "--exclude-module", "customtkinter",
    "--distpath", os.path.join(ROOT, "dist"),
    "--workpath", os.path.join(ROOT, "build"),
    "--specpath", os.path.join(ROOT, "build"),
    os.path.join(ROOT, "steam_switcher.py"),
], check=True)
print("\nBuilt:", os.path.join(ROOT, "dist", "SteamSwitcher.exe"))
