"""Open the official app of each IA the way the Start menu does.

Opening an app is an ordinary Windows action; nothing inside the app is
touched. Before opening an installed app, Pluribus confirms it is the real
one, because look-alike apps exist in the Store:

- packaged apps (MSIX): the package family name ends with the publisher hash,
  which is derived from the publisher's signing identity, and the entry must
  run the expected executable;
- unpackaged apps: the Start entry must point to the expected executable with
  a valid Authenticode signature from the expected organization.

Anything not confirmed (missing, ambiguous, unsigned) falls back to the web
version (fail-closed). The probe returns executable names only, never paths.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping

from pluribus.files import windows_program

PROBE_TIMEOUT_SECONDS = 40


@dataclass(frozen=True)
class TrustedApp:
    platform_id: str
    executable: str
    publisher_hash: str | None = None   # packaged apps
    aumid: str | None = None            # unpackaged apps
    signer_org: str | None = None       # unpackaged apps
    app_id: str | None = None           # packaged apps with several entries: the one that is this IA


# Confirmed on 19/12/2026 against the installed packages and signatures.
# The OpenAI package has two Start entries running ChatGPT.exe: "App" (ChatGPT) and "Skydive".
TRUSTED_APPS: tuple[TrustedApp, ...] = (
    TrustedApp("chatgpt", "ChatGPT.exe", publisher_hash="2p2nqsd0c76g0", app_id="App"),   # OpenAI
    TrustedApp("claude", "Claude.exe", publisher_hash="pzs8sxrjxfjjc"),     # Anthropic, PBC
    TrustedApp("muse", "Muse.Root.exe", publisher_hash="8xx8rvfyw5nnt"),    # Meta
    TrustedApp("gemini", "Gemini.exe", aumid="com.google.gemini.windows", signer_org="Google LLC"),
)


@dataclass(frozen=True)
class StartEntry:
    """One Start menu app as reported by the probe."""
    aumid: str
    executable: str
    packaged: bool
    signature_kind: str = ""     # packaged: Store, Developer, System or None
    signature_status: str = ""   # unpackaged: Authenticode status (Valid, NotSigned...)
    signer_org: str = ""


@dataclass(frozen=True)
class LaunchDecision:
    platform_id: str
    aumid: str | None
    reason: str

    @property
    def desktop(self) -> bool:
        return self.aumid is not None


def _matches(trusted: TrustedApp, entry: StartEntry) -> bool:
    if entry.executable.casefold() != trusted.executable.casefold():
        return False
    if trusted.publisher_hash is not None:
        family, _, app = entry.aumid.partition("!")
        return (entry.packaged and app != "" and family.endswith("_" + trusted.publisher_hash)
                and (trusted.app_id is None or app == trusted.app_id)
                and entry.signature_kind in ("Store", "Developer", "System"))
    return (not entry.packaged and entry.aumid == trusted.aumid and entry.signature_status == "Valid"
            and entry.signer_org == trusted.signer_org)


def decide(platform_id: str, entries: Iterable[StartEntry],
           trusted_apps: tuple[TrustedApp, ...] = TRUSTED_APPS) -> LaunchDecision:
    trusted = [app for app in trusted_apps if app.platform_id == platform_id]
    if not trusted:
        return LaunchDecision(platform_id, None, "Sem app instalado conhecido; abrindo a versão web.")
    found = sorted({entry.aumid for entry in entries for app in trusted if _matches(app, entry)})
    if len(found) == 1:
        return LaunchDecision(platform_id, found[0], "App oficial instalado e confirmado.")
    if len(found) > 1:
        return LaunchDecision(platform_id, None, "Mais de um app encontrado; abrindo a versão web por segurança.")
    return LaunchDecision(platform_id, None, "App oficial não confirmado neste PC; abrindo a versão web.")


# The probe only looks at the Start entries that could be one of the trusted apps.
_PROBE = r"""
$ErrorActionPreference = 'Stop'
$hashes = @(%HASHES%)
$aumids = @(%AUMIDS%)
$out = @()
# One package query for the whole probe (querying per Start entry made a cold start slow).
$packages = @{}
foreach ($p in Get-AppxPackage) {
  $f = [string]$p.PackageFamilyName
  if (($hashes | Where-Object { $f.EndsWith('_' + $_) }) -and -not $packages.ContainsKey($f)) { $packages[$f] = $p }
}
$folder = (New-Object -ComObject Shell.Application).Namespace('shell:AppsFolder')
foreach ($item in $folder.Items()) {
  $id = [string]$item.Path
  if ($id.Contains('!')) {
    $family, $app = $id.Split('!', 2)
    if (-not $packages.ContainsKey($family)) { continue }
    try {
      $package = $packages[$family]
      $manifest = Get-AppxPackageManifest $package
      $entry = $manifest.Package.Applications.Application | Where-Object { $_.Id -eq $app } | Select-Object -First 1
      if (-not $entry) { continue }
      $out += [pscustomobject]@{ aumid = $id; packaged = $true; executable = (Split-Path ([string]$entry.Executable) -Leaf);
        signature_kind = [string]$package.SignatureKind; signature_status = ''; signer_org = '' }
    } catch { continue }
  } elseif ($aumids -contains $id) {
    try {
      $target = [string]$item.ExtendedProperty('System.Link.TargetParsingPath')
      if (-not $target) { continue }
      $signature = Get-AuthenticodeSignature -LiteralPath $target
      $org = ''
      if ($signature.SignerCertificate) {
        $m = [regex]::Match($signature.SignerCertificate.Subject, 'O=("[^"]+"|[^,]+)')
        if ($m.Success) { $org = $m.Groups[1].Value.Trim('"') }
      }
      $out += [pscustomobject]@{ aumid = $id; packaged = $false; executable = (Split-Path $target -Leaf);
        signature_kind = ''; signature_status = [string]$signature.Status; signer_org = $org }
    } catch { continue }
  }
}
ConvertTo-Json -InputObject @($out) -Compress
"""


def _quote(values: Iterable[str]) -> str:
    return ",".join("'" + value.replace("'", "''") + "'" for value in values)


def probe_script(trusted_apps: tuple[TrustedApp, ...] = TRUSTED_APPS) -> str:
    hashes = [app.publisher_hash for app in trusted_apps if app.publisher_hash]
    aumids = [app.aumid for app in trusted_apps if app.aumid]
    return _PROBE.replace("%HASHES%", _quote(hashes)).replace("%AUMIDS%", _quote(aumids))


def parse_probe(output: str) -> tuple[StartEntry, ...]:
    try:
        raw = json.loads(output)
    except ValueError:
        return ()
    if type(raw) is dict:
        raw = [raw]
    if type(raw) is not list:
        return ()
    entries = []
    for item in raw:
        if type(item) is not dict:
            continue
        try:
            entries.append(StartEntry(
                aumid=str(item["aumid"]), executable=str(item["executable"]), packaged=item["packaged"] is True,
                signature_kind=str(item.get("signature_kind") or ""),
                signature_status=str(item.get("signature_status") or ""),
                signer_org=str(item.get("signer_org") or ""),
            ))
        except KeyError:
            continue
    return tuple(entries)


def probe_start_entries(runner: Callable[[list[str]], str] | None = None) -> tuple[StartEntry, ...]:
    """Run the probe; any failure means no confirmed app (the web version is used)."""
    command = [windows_program("powershell.exe"), "-NoProfile", "-NonInteractive",
               "-Command", probe_script()]
    if runner is None:
        def runner(args: list[str]) -> str:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=PROBE_TIMEOUT_SECONDS, creationflags=flags, check=False)
            return result.stdout if result.returncode == 0 else ""
    try:
        return parse_probe(runner(command))
    except (OSError, subprocess.SubprocessError):
        return ()


class AppLauncher:
    """Finds the confirmed apps (in the background when asked), then opens them on request.

    A probe that confirmed nothing is not kept: it may have failed or timed out, so the
    next request probes again instead of sending every IA to the web for the whole session.
    """

    def __init__(self, web_urls: Mapping[str, str], probe: Callable[[], tuple[StartEntry, ...]] = probe_start_entries,
                 open_shell: Callable[[str], None] | None = None,
                 open_url: Callable[[str], bool] | None = None) -> None:
        self._web_urls = dict(web_urls)
        self._probe = probe
        self._entries: tuple[StartEntry, ...] | None = None
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._open_shell = open_shell or (lambda target: os.startfile(target))  # type: ignore[attr-defined]
        self._open_url = open_url or _open_url_with_qt

    def prefetch(self) -> None:
        """Start the probe in the background (e.g. when the window opens), so the first click is quick."""
        with self._lock:
            if self._entries is not None or self._worker is not None:
                return
            self._worker = threading.Thread(target=self._run_probe, name="pluribus-app-probe", daemon=True)
            self._worker.start()

    def _run_probe(self) -> None:
        try:
            entries = self._probe()
        except Exception:  # noqa: BLE001 - any failure means "nothing confirmed"
            entries = ()
        with self._lock:
            self._entries = entries if entries else None
            self._worker = None

    def installed(self, platform_id: str) -> bool | None:
        """Is the official app on this PC? None while nobody knows yet. Never waits."""
        entries = self._entries
        return None if entries is None else decide(platform_id, entries).desktop

    @property
    def searching(self) -> bool:
        return self._worker is not None

    def decision(self, platform_id: str) -> LaunchDecision:
        worker = self._worker
        if worker is not None:
            worker.join(PROBE_TIMEOUT_SECONDS + 5)
        if self._entries is None:
            self._run_probe()
        return decide(platform_id, self._entries or ())

    def open(self, platform_id: str) -> tuple[bool, str]:
        """Returns (opened, message for the user)."""
        decision = self.decision(platform_id)
        if decision.desktop:
            try:
                self._open_shell("shell:AppsFolder\\" + decision.aumid)
                return True, "App oficial aberto."
            except OSError:
                pass  # fall back to the web version below
        url = self._web_urls.get(platform_id)
        if not url or not url.startswith("https://"):
            return False, "Não foi possível abrir esta IA."
        if self._open_url(url):
            return True, decision.reason if not decision.desktop else "App não abriu; abrindo a versão web."
        return False, "Não foi possível abrir esta IA."


def _open_url_with_qt(url: str) -> bool:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    return QDesktopServices.openUrl(QUrl(url))
