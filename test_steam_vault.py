"""Tests for steam_vault.py. They use a fake Steam folder in a temp dir; the real install is never touched.

Run:  py -3 -m unittest test_steam_vault -v
"""
import ctypes
import os
import shutil
import tempfile
import unittest
from unittest import mock

import steam_vault as sv


def seal(data: bytes, entropy: str) -> str:
    """Test-only helper: make a real DPAPI blob the way Steam does (CurrentUser, entropy=name)."""
    inb, _a = sv._blob(data)
    ent, _b = sv._blob(entropy.encode())
    out = sv._BLOB()
    assert ctypes.windll.crypt32.CryptProtectData(ctypes.byref(inb), None, ctypes.byref(ent), None, None, 1,
                                                  ctypes.byref(out))
    sealed = ctypes.string_at(out.pbData, out.cbData)
    sv._kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))
    return sealed.hex()


SID_A, SID_B = "76561190000000001", "76561190000000002"
KEY_A, KEY_B = sv.connectcache_key("alpha"), sv.connectcache_key("bravo")
BLOB_A, BLOB_B = seal(b"token-alpha", "alpha"), seal(b"token-bravo", "bravo")


def user_block(sid, name, persona, autologin, ts):
    return (f'\t"{sid}"\n\t{{\n\t\t"AccountName"\t\t"{name}"\n\t\t"PersonaName"\t\t"{persona}"\n'
            f'\t\t"RememberPassword"\t\t"1"\n\t\t"WantsOfflineMode"\t\t"0"\n'
            f'\t\t"SkipOfflineModeWarning"\t\t"0"\n\t\t"AutoLogin"\t\t"{autologin}"\n'
            f'\t\t"timestamp"\t\t"{ts}"\n\t}}\n')


def loginusers(include_b=True):
    body = user_block(SID_A, "alpha", "Alpha", 1, 1700000000)
    if include_b:
        body += user_block(SID_B, "bravo", "Bravo \\\"B\\\"", 0, 1700000001)
    return '"users"\n{\n' + body + "}\n"


def config(include_b=True, machine_key=KEY_A):
    accts = '\t\t\t\t\t"alpha"\n\t\t\t\t\t{\n\t\t\t\t\t\t"SteamID"\t\t"%s"\n\t\t\t\t\t}\n' % SID_A
    if include_b:
        accts += '\t\t\t\t\t"bravo"\n\t\t\t\t\t{\n\t\t\t\t\t\t"SteamID"\t\t"%s"\n\t\t\t\t\t}\n' % SID_B
    return ('"InstallConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n'
            '\t\t\t\t"BaseInstallFolder_1"\t\t"D:\\\\SteamLibrary"\n'
            '\t\t\t\t"Accounts"\n\t\t\t\t{\n' + accts + '\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n'
            '\t"Authentication"\n\t{\n\t\t"RememberedMachineID"\n\t\t{\n'
            f'\t\t\t"{machine_key}"\t\t"eyJhbGciOi.payload.signature"\n\t\t}}\n\t}}\n'
            '\t"Music"\n\t{\n\t\t"Volume"\t\t"0.5"\n\t}\n}\n')


def local(include_b=True, key_b=KEY_B):
    cc = f'\t\t\t\t\t"{KEY_A}"\t\t"{BLOB_A}"\n'
    if include_b:
        cc += f'\t\t\t\t\t"{key_b}"\t\t"{BLOB_B}"\n'
    return ('"MachineUserConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n'
            '\t\t\t\t"ConnectCache"\n\t\t\t\t{\n' + cc + '\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n')


class FakeRegistry:
    def __init__(self, value="alpha"):
        self.value = value

    def get_autologin(self):
        return self.value

    def set_autologin(self, v):
        self.value = v


class FakeProcesses:
    def __init__(self, alive=("steam.exe", "steamwebhelper.exe"), killable=True):
        self.alive, self.killable, self.started, self.stop_calls = list(alive), killable, 0, 0

    def running(self):
        return list(self.alive)

    def stop(self, exe):
        self.stop_calls += 1
        if not self.killable:
            raise sv.VaultError("Could not close steamservice.exe")
        self.alive = []

    def start(self, exe):
        self.started += 1


class VdfDocTests(unittest.TestCase):
    def test_untouched_text_round_trips_exactly(self):
        for text in (loginusers(), config(), local(), config().replace("\n", "\r\n")):
            self.assertEqual(sv.VdfDoc(text).text, text)

    def test_set_value_changes_only_that_value(self):
        doc = sv.VdfDoc(loginusers())
        doc.set_value(("users", SID_A), "timestamp", "1800000000")
        self.assertEqual(doc.text, loginusers().replace("1700000000", "1800000000"))

    def test_case_insensitive_keys(self):
        doc = sv.VdfDoc(loginusers())
        doc.set_value(("USERS", SID_A), "TimeStamp", "5")
        self.assertIn('"timestamp"\t\t"5"', doc.text)
        self.assertEqual(doc.text.count("imestamp"), 2)

    def test_insert_keeps_crlf(self):
        doc = sv.VdfDoc(config().replace("\n", "\r\n"))
        doc.set_value(("InstallConfigStore", "New", "Deep"), "k", "v")
        self.assertNotIn("\n", doc.text.replace("\r\n", ""))
        self.assertEqual(sv.VdfDoc(doc.text).find(("InstallConfigStore", "New", "Deep", "k")).value, "v")

    def test_insert_creates_file_structure_from_nothing(self):
        doc = sv.VdfDoc("")
        doc.set_value(sv.CONNECTCACHE, KEY_A, BLOB_A)
        self.assertEqual(sv.VdfDoc(doc.text).find(sv.CONNECTCACHE + (KEY_A,)).value, BLOB_A)

    def test_escaped_strings_are_left_alone(self):
        doc = sv.VdfDoc(config())
        self.assertEqual(doc.find(("InstallConfigStore", "Software", "Valve", "Steam",
                                   "BaseInstallFolder_1")).value, "D:\\SteamLibrary")
        doc.set_value(("InstallConfigStore", "Music"), "Volume", "1")
        self.assertIn('"D:\\\\SteamLibrary"', doc.text)

    def test_malformed_file_raises(self):
        with self.assertRaises(sv.VdfError):
            sv.VdfDoc('"users"\n{\n\t"x"\n\t{\n')


class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        steam = os.path.join(self.tmp, "Steam")
        os.makedirs(os.path.join(steam, "config"))
        open(os.path.join(steam, "steam.exe"), "wb").close()
        self.paths = sv.SteamPaths(steam, os.path.join(self.tmp, "LocalAppData", "Steam", "local.vdf"))
        self.write_live(loginusers(), config(), local())
        self.reg, self.procs = FakeRegistry(), FakeProcesses()
        self.sw = sv.Switcher(self.paths, os.path.join(self.tmp, "backups"), self.reg, self.procs)
        sv._open_cache.clear()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_live(self, lu, cfg, loc):
        for path, text in ((self.paths.loginusers, lu), (self.paths.config, cfg), (self.paths.local_vdf, loc)):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(text.encode())

    def live_bytes(self):
        out = {}
        for k, p in self.paths.files().items():
            with open(p, "rb") as f:
                out[k] = f.read()
        return out

    def captured_accounts(self):
        accounts = []
        for cap in sv.list_remembered(self.paths):
            acc = {"name": cap.persona, "category": "Main"}
            sv.apply_capture(acc, cap)
            accounts.append(acc)
        return accounts

    # ---- capture ----
    def test_capture_finds_all_four_pieces_verbatim(self):
        a, b = self.captured_accounts()
        self.assertEqual((a["user"], a["sid"], b["user"], b["sid"]), ("alpha", SID_A, "bravo", SID_B))
        self.assertEqual(a["pieces"]["connectcache"], {"key": KEY_A, "value": BLOB_A})
        self.assertEqual(a["pieces"]["machineid"]["key"], KEY_A)
        self.assertNotIn("machineid", b["pieces"])  # optional piece, absent for bravo
        self.assertEqual(sv.missing_pieces(a), [])
        self.assertEqual(sv.missing_pieces(b), [])
        self.assertIn('"AccountName"\t\t"bravo"', b["pieces"]["loginusers"])
        self.assertTrue(b["pieces"]["accounts"].startswith('"bravo"'))
        self.assertEqual(a["bound_to"], sv.fingerprint())

    def test_capture_maps_token_by_dpapi_not_by_key_guess(self):
        self.write_live(loginusers(), config(), local(key_b="abcdef012"))
        _, b = self.captured_accounts()
        self.assertEqual(b["pieces"]["connectcache"], {"key": "abcdef012", "value": BLOB_B})

    # ---- switching ----
    def test_switch_brings_back_an_account_steam_lost(self):
        accounts = self.captured_accounts()
        self.write_live(loginusers(False), config(False), local(False))  # Steam forgot bravo
        report = self.sw.switch(accounts[1], accounts)

        lu = sv.VdfDoc(sv.read_text(self.paths.loginusers))
        self.assertEqual(lu.find(("users", SID_B, "AutoLogin")).value, "1")
        self.assertEqual(lu.find(("users", SID_B, "RememberPassword")).value, "1")
        self.assertEqual(lu.find(("users", SID_A, "AutoLogin")).value, "0")
        self.assertGreater(int(lu.find(("users", SID_B, "timestamp")).value), 1700000001)
        self.assertEqual(lu.find(("users", SID_B, "PersonaName")).value, 'Bravo "B"')
        cfg = sv.VdfDoc(sv.read_text(self.paths.config))
        self.assertEqual(cfg.find(sv.ACCOUNTS_PATHS[0] + ("bravo", "SteamID")).value, SID_B)
        loc = sv.VdfDoc(sv.read_text(self.paths.local_vdf))
        self.assertEqual(loc.find(sv.CONNECTCACHE + (KEY_B,)).value, BLOB_B)  # same sealed bytes
        self.assertEqual(loc.find(sv.CONNECTCACHE + (KEY_A,)).value, BLOB_A)  # other account kept
        self.assertEqual(self.reg.value, "bravo")
        self.assertEqual((self.procs.started, report.missing), (1, []))
        self.assertEqual(len(accounts), 2)
        self.assertTrue(os.path.exists(os.path.join(report.backup_dir, "manifest.json")))

    def test_switch_only_touches_what_it_must(self):
        accounts = self.captured_accounts()
        before = self.live_bytes()
        self.sw.switch(accounts[1], accounts)
        after = self.live_bytes()
        self.assertEqual(after["config"], before["config"])  # everything already there
        self.assertEqual(after["local"], before["local"])
        changed = [(x, y) for x, y in zip(before["loginusers"].split(b"\n"), after["loginusers"].split(b"\n"))
                   if x != y]
        self.assertEqual(len(changed), 3)  # A AutoLogin, B AutoLogin, B timestamp

    def test_switch_is_idempotent(self):
        accounts = self.captured_accounts()
        self.write_live(loginusers(False), config(False), local(False))
        self.sw.switch(accounts[1], accounts)
        self.sw.switch(accounts[1], accounts)
        self.assertEqual(sv.read_text(self.paths.loginusers).count(SID_B), 1)
        self.assertEqual(sv.read_text(self.paths.local_vdf).count(KEY_B), 1)
        self.assertEqual(sv.read_text(self.paths.config).count('"bravo"'), 1)

    def test_crlf_files_stay_crlf_and_no_bom(self):
        accounts = self.captured_accounts()
        self.write_live(loginusers(False).replace("\n", "\r\n"), config(False).replace("\n", "\r\n"),
                        local(False).replace("\n", "\r\n"))
        self.sw.switch(accounts[1], accounts)
        for data in self.live_bytes().values():
            self.assertFalse(data.startswith(b"\xef\xbb\xbf"))
            self.assertNotIn(b"\n", data.replace(b"\r\n", b""))

    def test_newer_live_token_wins_and_is_saved(self):
        accounts = self.captured_accounts()
        renewed = seal(b"token-alpha-renewed", "alpha")
        self.write_live(loginusers(), config(), local().replace(BLOB_A, renewed))
        self.sw.switch(accounts[0], accounts)
        self.assertEqual(accounts[0]["pieces"]["connectcache"]["value"], renewed)
        self.assertIn(renewed, sv.read_text(self.paths.local_vdf))

    def test_absent_machine_id_is_not_invented(self):
        accounts = self.captured_accounts()
        self.write_live(loginusers(), config(machine_key="000000000"), local())
        self.sw.switch(accounts[1], accounts)
        self.assertNotIn(KEY_B, sv.read_text(self.paths.config))

    # ---- refusals ----
    def test_refuses_when_steam_cannot_be_closed(self):
        accounts = self.captured_accounts()
        self.procs.killable = False
        before = self.live_bytes()
        with self.assertRaises(sv.VaultError):
            self.sw.switch(accounts[1], accounts)
        self.assertEqual(self.live_bytes(), before)
        self.assertEqual((self.reg.value, self.procs.started), ("alpha", 0))

    def test_refuses_token_from_another_pc(self):
        accounts = self.captured_accounts()
        accounts[1]["bound_to"] = dict(accounts[1]["bound_to"], machine_guid="other-pc")
        before = self.live_bytes()
        with self.assertRaisesRegex(sv.VaultError, "different PC"):
            self.sw.switch(accounts[1], accounts)
        self.assertEqual((self.live_bytes(), self.procs.stop_calls), (before, 0))

    def test_refuses_token_that_does_not_open_here(self):
        accounts = self.captured_accounts()
        del accounts[1]["bound_to"]  # e.g. an old record copied in by hand
        accounts[1]["pieces"]["connectcache"]["value"] = seal(b"x", "someone-else")
        with self.assertRaisesRegex(sv.VaultError, "cannot be opened"):
            self.sw.switch(accounts[1], accounts)
        self.assertEqual(self.procs.stop_calls, 0)

    def test_missing_piece_is_reported_and_account_kept(self):
        self.write_live(loginusers(), config(), local(False))  # bravo never ticked "Remember me"
        accounts = self.captured_accounts()
        self.assertEqual(sv.missing_pieces(accounts[1]), [sv.PIECE_LABELS["connectcache"]])
        report = self.sw.switch(accounts[1], accounts)
        self.assertEqual(report.missing, [sv.PIECE_LABELS["connectcache"]])
        self.assertNotIn(KEY_B, sv.read_text(self.paths.local_vdf))  # nothing fabricated
        self.assertEqual(len(accounts), 2)

    def test_failed_write_rolls_everything_back(self):
        accounts = self.captured_accounts()
        self.write_live(loginusers(False), config(False), local(False))
        before = self.live_bytes()
        real = sv.atomic_write_text

        def flaky(path, text):
            if path == self.paths.local_vdf:
                raise OSError("disk full")
            real(path, text)

        with mock.patch.object(sv, "atomic_write_text", flaky):
            with self.assertRaisesRegex(sv.VaultError, "restored"):
                self.sw.switch(accounts[1], accounts)
        self.assertEqual(self.live_bytes(), before)
        self.assertEqual((self.reg.value, self.procs.started), ("alpha", 0))

    def test_backups_are_pruned(self):
        accounts = self.captured_accounts()
        self.sw.keep_backups = 3
        for _ in range(5):
            self.sw.switch(accounts[0], accounts)
        self.assertEqual(len(os.listdir(os.path.join(self.tmp, "backups"))), 3)


if __name__ == "__main__":
    unittest.main()
