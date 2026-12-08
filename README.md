<div align="center">

<img src="assets/logo.png" width="112" alt="Steam Switcher logo">

# Steam Account Switcher — Pro Edition

**Switch between your Steam accounts in one click. No passwords, no Steam Guard codes.**

[![Download](docs/badges/download.svg)](https://github.com/adi839/Steam-switcher/releases/latest/download/SteamSwitcher.exe)
&nbsp;
[![Release](docs/badges/version.svg)](https://github.com/adi839/Steam-switcher/releases/latest)
&nbsp;
![Windows](docs/badges/windows.svg)

<br>

<img src="docs/screenshots/accounts.png" alt="Accounts page" width="900">

</div>

---

## ✨ Features

| | |
|---|---|
| ⚡ **One-click switching** | Pick an account, press **Switch**: Steam closes, logs in as that account and opens again. |
| 🔐 **No password needed, ever** | Accounts are saved from Steam's own *Remember me* login. The app never asks for, stores or sends a password. |
| 🛡️ **Automatic ban check** | VAC, game and trade bans plus "days since last ban" are shown on every account, with no setup. |
| 🎮 **Games & hours** | Your most played games with hours, read automatically, plus an "All games" page with cover art, search and sorting. Add a free Steam Web API key to see the whole library. |
| 🎨 **6 themes** | Aurora, Glass, Midnight, Ember, Daylight and OLED, plus accent colour, blur and motion. |
| 🖼️ **Your own background** | Put any picture behind the glass, with any theme: your Windows wallpaper, one from the built-in gallery, or your own images. |
| 🗂️ **Organised** | Categories (Main, Smurf, Storage, Other), live search (`Ctrl+F`), notes and email for each account. |
| 💾 **Safe by design** | Steam's files are backed up before every switch (last 10 kept) and restored automatically if anything fails. |
| 🧩 **Small touches** | System tray, start with Windows, password generator, one-click import of every remembered account. |

## 📥 Download & install

1. Go to **[Releases](https://github.com/adi839/Steam-switcher/releases/latest)** and download **`SteamSwitcher.exe`**.
2. Put it anywhere you like (Desktop, a folder, …) and double-click it. Nothing to install.
3. Windows may show *"Windows protected your PC"*, because the exe isn't code-signed. Click **More info → Run anyway**.

> **Requirements:** Windows 10 or 11 with the Microsoft Edge WebView2 Runtime (already built into Windows 11 and up-to-date Windows 10).
> If the window stays blank, install the runtime from [Microsoft](https://developer.microsoft.com/microsoft-edge/webview2/).

**Updating:** download the new `SteamSwitcher.exe` and replace the old one. Your accounts and settings stay where they are.

## 🚀 How to use

**Add an account**
1. Open Steam and log in to the account, with **Remember me** ticked.
2. In Steam Switcher, open **Add**. The account Steam is logged in to is detected automatically.
3. Give it a name and category, then press **Save this account**. Already have several remembered accounts? Press **Import all**.

**Switch**
Press **Switch** on any card. You'll see each step live: *Closing Steam → Reading Steam files → Starting Steam*. Steam opens already logged in.

If an account shows **Needs login**, Steam's saved login for it is missing or expired. Log in to it once in Steam with *Remember me* ticked, and the app picks it up again by itself.

<div align="center">
<img src="docs/screenshots/add.png" alt="Add an account" width="49%">
<img src="docs/screenshots/settings.png" alt="Settings" width="49%">
</div>

## 🎨 Themes

<div align="center">
<img src="docs/screenshots/themes.png" alt="All themes" width="900">
</div>

## 🖼️ Backgrounds

**Settings → Background → Picture**, then choose:

- **Windows wallpaper**: whatever your desktop shows.
- **The gallery**: 19 sakura wallpapers built into the app.
- **Add your own**: any JPG, PNG or WebP. You can pick several at once and remove them later.

A picture works with every theme, so you can combine Daylight with your wallpaper and a light blur, for example. The **Glass blur** slider sets how frosted the panels look.

<div align="center">
<img src="docs/screenshots/picture.png" alt="Daylight theme with a picture background" width="49%">
<img src="docs/screenshots/picture-settings.png" alt="Background picture gallery" width="49%">
</div>

## 🛡️ Bans & games

- **Bans** are read from the account's public Steam profile: VAC bans, game bans, trade bans and days since the last ban. They're checked on startup and every 6 hours.
- **Games** come from the playtime the Steam client records on this PC for each account, plus the games the profile shows as recently played.
- **Want the full library?** Get a free key at [steamcommunity.com/dev/apikey](https://steamcommunity.com/dev/apikey) and paste it in **Settings → Steam Web API key**. One key works for all accounts and also adds community bans.
- **All games page.** Open an account and click **View all … games** (shown when it has more than 6). The page opens in your browser with cover art, your top 10, hours and a playtime bar for each game, totals, search, sorting and a "Played only" filter.

<div align="center">
<img src="docs/screenshots/games.png" alt="All games page" width="900">
</div>

## 🔒 Security & privacy

- **No passwords.** The app reuses the login token Steam already saved when you ticked *Remember me*. That token is encrypted by Windows (DPAPI) and only works for **your Windows user on this PC**.
- **Tokens are copied byte for byte.** They are never decrypted, so they never appear in plain text.
- **Copied to another PC or Windows user?** The saved logins won't work there, and the app detects this and refuses to use them rather than breaking Steam's login.
- **Your data stays local.** It lives in `%APPDATA%\SteamSwitcherPro` (accounts, settings, backups, your own pictures). The only network requests go to Steam's public profile pages and API. Don't share that folder: it contains your login tokens.
- **Nothing is replaced wholesale.** Steam's files are edited in place, keeping their exact format, and written atomically. Every switch is backed up first.

## 🛠️ Run or build from source

```powershell
git clone https://github.com/adi839/Steam-switcher
cd Steam-switcher
py -3 -m pip install -r requirements.txt
py -3 steam_switcher.py
```

Build the exe yourself (output: `dist\SteamSwitcher.exe`):

```powershell
py -3 -m pip install pyinstaller
py -3 build.py
```

Run the tests: `py -3 -m unittest test_steam_vault -v`

| File | What it is |
|---|---|
| `steam_switcher.py` | The app window (pywebview / WebView2), account list, Steam profile data |
| `steam_vault.py` | Everything that touches Steam's login files, the registry and the Steam process |
| `ui/` | The interface (HTML, CSS, JavaScript) |
| `backgrounds/` | The built-in picture gallery |
| `test_steam_vault.py` | Tests for the switching logic, run against a fake Steam folder |

## ⚠️ Disclaimer

This is an independent project and is not affiliated with or endorsed by Valve or Steam. It only uses Steam's own remembered-login mechanism on your own PC. Use it at your own risk.

<div align="center">

Made with ❤️ by **_gabyro**

</div>
