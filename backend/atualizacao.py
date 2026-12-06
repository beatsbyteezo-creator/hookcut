"""Verificador e instalador de versões publicadas nas Releases do Hookcut."""
from __future__ import annotations

import hashlib
import html
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import tempfile
import threading
import re
import xml.etree.ElementTree as ET
from urllib.request import Request, urlopen
from zipfile import ZipFile


class GitHubUpdater:
    def __init__(self, root: Path, owner: str, repository: str, bundle_root: Path | None = None):
        self.root = Path(root).resolve()
        self.bundle_root = Path(bundle_root).resolve() if bundle_root else self.root
        self.frozen = bool(getattr(sys, "frozen", False))
        self.executable = Path(sys.executable).resolve() if self.frozen else None
        self.owner = owner
        self.repository = repository
        try:
            self.version = str(json.loads((self.bundle_root / "version.json").read_text("utf-8"))["version"])
        except (OSError, ValueError, KeyError, TypeError):
            self.version = "0.1.0"
        self._lock = threading.Lock()
        self._state = {"status": "idle", "currentVersion": self.version, "version": None,
                       "percent": 0, "notes": "", "message": ""}
        self._release = None

    @staticmethod
    def _version(value):
        try:
            return tuple(int(part) for part in str(value).lstrip("v").split(".")[:3])
        except ValueError:
            return ()

    @staticmethod
    def _read(url, timeout=20):
        request = Request(url, headers={"User-Agent": "Hookcut-Updater", "Accept": "application/vnd.github+json"})
        with urlopen(request, timeout=timeout) as response:
            return response.read()

    def snapshot(self):
        with self._lock:
            return dict(self._state)

    def _report(self, **values):
        with self._lock:
            self._state.update(values)

    def check_async(self):
        with self._lock:
            if self._state["status"] in {"checking", "downloading", "installing", "ready"}:
                return
            self._state.update(status="checking", message="")
        threading.Thread(target=self._check, name="HookcutUpdateCheck", daemon=True).start()

    def _check(self):
        endpoint = f"https://api.github.com/repos/{self.owner}/{self.repository}/releases/latest"
        try:
            try:
                release = json.loads(self._read(endpoint).decode("utf-8"))
                if release.get("draft") or release.get("prerelease"):
                    self._report(status="current")
                    return
                version = str(release.get("tag_name", "")).lstrip("v")
                assets = {item.get("name"): item for item in release.get("assets", [])}
                package_name = "Hookcut.exe" if self.frozen else "Hookcut-Update.zip"
                checksum_name = package_name + ".sha256"
                bundle = assets.get(package_name)
                checksum = assets.get(checksum_name)
                if not version or not bundle or not checksum:
                    raise ValueError("A release ainda não contém o pacote completo do Hookcut.")
                self._release = {"version": version, "notes": str(release.get("body") or "")[:5000],
                                 "bundle": bundle["browser_download_url"], "checksum": checksum["browser_download_url"],
                                 "size": int(bundle.get("size") or 0), "filename": package_name}
            except Exception:
                # O feed Atom não consome a cota pequena da API REST do GitHub.
                feed_url = f"https://github.com/{self.owner}/{self.repository}/releases.atom"
                feed = ET.fromstring(self._read(feed_url).decode("utf-8"))
                entry = feed.find("{http://www.w3.org/2005/Atom}entry")
                if entry is None:
                    raise ValueError("Ainda não há uma release publicada para o Hookcut.")
                link = entry.find("{http://www.w3.org/2005/Atom}link")
                title = entry.findtext("{http://www.w3.org/2005/Atom}title", "")
                version_match = re.search(r"v?(\d+\.\d+\.\d+)", (link.get("href", "") if link is not None else "") + " " + title)
                if not version_match:
                    raise ValueError("Não consegui identificar a versão no feed público do GitHub.")
                version = version_match.group(1)
                content = entry.findtext("{http://www.w3.org/2005/Atom}content", "")
                notes = re.sub(r"<[^>]+>", " ", html.unescape(content)).strip()
                base = f"https://github.com/{self.owner}/{self.repository}/releases/download/v{version}"
                package_name = "Hookcut.exe" if self.frozen else "Hookcut-Update.zip"
                self._release = {"version": version, "notes": notes[:5000],
                                 "bundle": f"{base}/{package_name}",
                                 "checksum": f"{base}/{package_name}.sha256", "size": 0,
                                 "filename": package_name}
            if self._version(version) <= self._version(self.version):
                self._report(status="current", version=None, percent=0)
            else:
                self._report(status="available", version=version, notes=self._release["notes"], percent=0)
        except Exception as error:
            self._report(status="error", message="Não consegui verificar atualizações agora. Confira sua conexão e tente novamente.",
                          detail=str(error)[:500])

    def start(self):
        with self._lock:
            if self._state["status"] in {"downloading", "installing", "ready"}:
                return
            if not self._release:
                self._state.update(status="checking", message="Verificando a versão mais recente…")
        threading.Thread(target=self._download_and_apply, name="HookcutUpdateInstall", daemon=True).start()

    def _download_and_apply(self):
        try:
            if not self._release:
                self._check()
            release = self._release
            if not release or self._version(release["version"]) <= self._version(self.version):
                raise RuntimeError("Não há uma atualização nova disponível.")
            self._report(status="downloading", percent=0, message="Baixando a atualização…")
            temp = Path(tempfile.mkdtemp(prefix="hookcut-update-"))
            archive = temp / release.get("filename", "Hookcut-Update.zip")
            digest = hashlib.sha256()
            request = Request(release["bundle"], headers={"User-Agent": "Hookcut-Updater"})
            with urlopen(request, timeout=30) as response, archive.open("wb") as output:
                total = int(response.headers.get("Content-Length") or release.get("size") or 0)
                received = 0
                while block := response.read(1024 * 1024):
                    output.write(block)
                    digest.update(block)
                    received += len(block)
                    if total:
                        self._report(percent=min(99, int(received * 100 / total)),
                                     message=f"Baixando a atualização · {received // 1048576} de {max(1,total // 1048576)} MB")
            checksum_text = self._read(release["checksum"]).decode("ascii", "replace")
            expected = checksum_text.split()[0].strip().lower()
            if len(expected) != 64 or digest.hexdigest() != expected:
                raise RuntimeError("A verificação de integridade da atualização falhou.")
            self._report(status="installing", percent=100, message="Verificando e aplicando os arquivos…")
            if self.frozen:
                updates = self.root / "hookcut-updates"
                updates.mkdir(parents=True, exist_ok=True)
                staged = updates / "Hookcut.new.exe"
                shutil.copy2(archive, staged)
                self._staged_executable = staged
                self._report(status="ready", percent=100, currentVersion=release["version"],
                             message="O executável foi atualizado com segurança. Reinicie o Hookcut.")
                return
            stage = temp / "stage"
            stage.mkdir()
            with ZipFile(archive) as bundle:
                members = []
                for item in bundle.infolist():
                    name = item.filename.replace("\\", "/")
                    path = PurePosixPath(name)
                    if path.is_absolute() or ".." in path.parts or not path.parts:
                        raise RuntimeError("O pacote de atualização contém um caminho inválido.")
                    if item.is_dir():
                        continue
                    allowed = path.parts[0] in {"backend", "frontend"} or (len(path.parts) == 1 and path.name in {
                        "version.json", "requirements.txt", "README.md", "Hookcut.bat", "Hookcut.vbs"})
                    if allowed:
                        members.append((item, Path(*path.parts)))
                names = {relative.as_posix() for _, relative in members}
                if "backend/app.py" not in names or "frontend/index.html" not in names or "version.json" not in names:
                    raise RuntimeError("O pacote não contém os arquivos principais do Hookcut.")
                for item, relative in members:
                    destination = stage / relative
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(item) as source, destination.open("wb") as target:
                        shutil.copyfileobj(source, target)
            staged_version = json.loads((stage / "version.json").read_text("utf-8"))["version"]
            if str(staged_version) != release["version"]:
                raise RuntimeError("A versão do pacote não corresponde à versão publicada.")
            files = sorted((item for item in stage.rglob("*") if item.is_file()), key=lambda item: item.name == "version.json")
            for source in files:
                relative = source.relative_to(stage)
                target = self.root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(source, target)
            self.version = str(staged_version)
            self._report(status="ready", percent=100, currentVersion=self.version,
                         message="Atualização aplicada. O Hookcut vai reiniciar.")
        except Exception as error:
            self._report(status="error", message="A atualização não foi aplicada. Tente novamente.", detail=str(error)[:500])

    def prepare_executable_replacement(self, process_id: int) -> Path:
        if not self.frozen or not self.executable:
            raise RuntimeError("Este Hookcut não está em modo executável.")
        staged = getattr(self, "_staged_executable", None)
        if not staged or not staged.is_file():
            raise RuntimeError("O executável atualizado não foi encontrado.")
        target = self.executable

        def quote(value: Path | str) -> str:
            return '"' + str(value).replace('"', '""') + '"'

        script = f'''Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
Set svc = GetObject("winmgmts:\\\\.\\root\\cimv2")
Do
  Set procs = svc.ExecQuery("SELECT * FROM Win32_Process WHERE ProcessId = {int(process_id)}")
  If procs.Count = 0 Then Exit Do
  WScript.Sleep 250
Loop
target = {quote(target)}
staged = {quote(staged)}
backup = target & ".old"
On Error Resume Next
If fso.FileExists(backup) Then fso.DeleteFile backup, True
fso.MoveFile target, backup
If Err.Number <> 0 Then WScript.Quit 2
Err.Clear
fso.MoveFile staged, target
If Err.Number <> 0 Then
  Err.Clear
  fso.MoveFile backup, target
  WScript.Quit 3
End If
fso.DeleteFile backup, True
sh.Run Chr(34) & target & Chr(34), 0, False
'''
        helper = Path(tempfile.gettempdir()) / f"Hookcut-ApplyUpdate-{process_id}.vbs"
        helper.write_text(script, encoding="utf-16")
        return helper
