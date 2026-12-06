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
import time
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.request import Request, urlopen
from zipfile import ZipFile


class GitHubUpdater:
    def __init__(self, root: Path, owner: str, repository: str, bundle_root: Path | None = None):
        self.root = Path(root).resolve()
        self.bundle_root = Path(bundle_root).resolve() if bundle_root else self.root
        self.frozen = bool(getattr(sys, "frozen", False))
        self.executable = Path(sys.executable).resolve() if self.frozen else None
        self.installed = self.frozen and self.executable.with_name("installed.marker").is_file()
        self.package_name = ("Hookcut-Setup.exe" if self.installed else "Hookcut.exe") if self.frozen else "Hookcut-Update.zip"
        self.owner = owner
        self.repository = repository
        try:
            self.version = str(json.loads((self.bundle_root / "version.json").read_text("utf-8"))["version"])
        except (OSError, ValueError, KeyError, TypeError):
            self.version = "0.1.0"
        self._lock = threading.Lock()
        self._monitor_stop = threading.Event()
        self._monitor_thread = None
        self._visible = True
        self._initial_check = True
        self._pending_version = None
        self._pending_from_previous_run = False
        data_root = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or Path.home())
        self._pending_path = data_root / "Hookcut" / "pending-update.json"
        try:
            pending = json.loads(self._pending_path.read_text("utf-8"))
            if pending.get("currentVersion") == self.version:
                self._pending_version = str(pending.get("version") or "") or None
                self._pending_from_previous_run = bool(self._pending_version)
        except (OSError, ValueError, TypeError):
            pass
        self._state = {"status": "idle", "currentVersion": self.version, "version": None,
                       "percent": 0, "notes": "", "message": "", "required": False}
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

    def set_visible(self, visible: bool):
        with self._lock:
            self._visible = bool(visible)

    def start_monitoring(self, interval=600):
        if self._monitor_thread and self._monitor_thread.is_alive():
            return
        self._monitor_stop.clear()
        def monitor():
            while not self._monitor_stop.wait(interval):
                self._check(background=True)
        self._monitor_thread = threading.Thread(target=monitor, name="HookcutUpdateMonitor", daemon=True)
        self._monitor_thread.start()

    def close(self):
        self._monitor_stop.set()

    def _save_pending(self, version, notes=""):
        try:
            self._pending_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._pending_path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"currentVersion": self.version, "version": version,
                                             "notes": notes}, ensure_ascii=False), "utf-8")
            os.replace(temporary, self._pending_path)
            self._pending_version = version
        except OSError:
            pass

    def _clear_pending(self):
        try:
            self._pending_path.unlink(missing_ok=True)
        except OSError:
            pass
        self._pending_version = None

    def _download_asset(self, url, destination, expected_size=0):
        def sequential():
            digest = hashlib.sha256()
            request = Request(url, headers={"User-Agent": "Hookcut-Updater", "Accept-Encoding": "identity"})
            with urlopen(request, timeout=60) as response, destination.open("wb") as output:
                total = int(response.headers.get("Content-Length") or expected_size or 0)
                received = 0
                while block := response.read(1024 * 1024):
                    output.write(block)
                    digest.update(block)
                    received += len(block)
                    if total:
                        self._report(percent=min(99, int(received * 100 / total)),
                                     message=f"Baixando a atualização · {received // 1048576} de {max(1,total // 1048576)} MB")
            return digest.hexdigest()

        chunk_size = 8 * 1024 * 1024
        try:
            head = Request(url, headers={"User-Agent": "Hookcut-Updater"}, method="HEAD")
            with urlopen(head, timeout=20) as response:
                total = int(response.headers.get("Content-Length") or expected_size or 0)
                if response.headers.get("Accept-Ranges", "").lower() != "bytes" or total < chunk_size * 2:
                    return sequential()
        except Exception:
            return sequential()

        ranges = [(start, min(start + chunk_size, total) - 1)
                  for start in range(0, total, chunk_size)]
        parts_dir = destination.with_name(destination.name + ".parts")
        shutil.rmtree(parts_dir, ignore_errors=True)
        parts_dir.mkdir(parents=True, exist_ok=True)
        progress_lock = threading.Lock()
        part_progress = [0] * len(ranges)
        downloaded = 0
        last_percent = -1

        def report_part(index, amount):
            nonlocal downloaded, last_percent
            with progress_lock:
                downloaded += amount - part_progress[index]
                part_progress[index] = amount
                percent = min(99, int(downloaded * 100 / total))
                should_report = percent > last_percent
                if should_report:
                    last_percent = percent
            if should_report:
                self._report(percent=percent,
                             message=f"Baixando a atualização · {percent}% · {min(4,len(ranges))} conexões")

        def fetch_part(index, byte_range):
            start, end = byte_range
            expected_bytes = end - start + 1
            part = parts_dir / f"{index:04d}.part"
            last_error = None
            for attempt in range(3):
                report_part(index, 0)
                received = 0
                try:
                    request = Request(url, headers={
                        "User-Agent": "Hookcut-Updater", "Accept-Encoding": "identity",
                        "Range": f"bytes={start}-{end}",
                    })
                    with urlopen(request, timeout=60) as response:
                        expected_range = f"bytes {start}-{end}/{total}"
                        if response.status != 206 or response.headers.get("Content-Range") != expected_range:
                            raise RuntimeError("O GitHub não confirmou um bloco válido da atualização.")
                        with part.open("wb") as output:
                            while block := response.read(1024 * 1024):
                                output.write(block)
                                received += len(block)
                                report_part(index, received)
                    if received != expected_bytes:
                        raise RuntimeError("Um bloco da atualização chegou incompleto.")
                    return part
                except Exception as error:
                    last_error = error
                    part.unlink(missing_ok=True)
                    report_part(index, 0)
                    if attempt < 2:
                        time.sleep(0.4 * (attempt + 1))
            raise RuntimeError(f"Falha ao baixar um bloco: {last_error}")

        try:
            try:
                with ThreadPoolExecutor(max_workers=min(4, len(ranges))) as pool:
                    futures = [pool.submit(fetch_part, index, byte_range)
                               for index, byte_range in enumerate(ranges)]
                    for future in as_completed(futures):
                        future.result()
            except Exception:
                shutil.rmtree(parts_dir, ignore_errors=True)
                self._report(percent=0, message="Tentando conexão compatível…")
                return sequential()
            digest = hashlib.sha256()
            with destination.open("wb") as output:
                for index in range(len(ranges)):
                    part = parts_dir / f"{index:04d}.part"
                    with part.open("rb") as source:
                        while block := source.read(1024 * 1024):
                            output.write(block)
                            digest.update(block)
            if destination.stat().st_size != total:
                raise RuntimeError("O arquivo recebido ficou incompleto.")
            return digest.hexdigest()
        finally:
            shutil.rmtree(parts_dir, ignore_errors=True)

    def _check(self, background=False):
        with self._lock:
            if self._state["status"] in {"downloading", "installing", "ready"}:
                return
            if background and self._state["status"] == "checking":
                return
            previous_status = self._state["status"]
            initial = self._initial_check
            if not background and previous_status != "checking":
                self._state.update(status="checking", message="")
        endpoint = f"https://api.github.com/repos/{self.owner}/{self.repository}/releases/latest"
        try:
            try:
                release = json.loads(self._read(endpoint).decode("utf-8"))
                if release.get("draft") or release.get("prerelease"):
                    self._clear_pending()
                    self._report(status="current", version=None, notes="", percent=0, required=False,
                                 message="", detail="")
                    self._initial_check = False
                    self._pending_from_previous_run = False
                    return
                version = str(release.get("tag_name", "")).lstrip("v")
                assets = {item.get("name"): item for item in release.get("assets", [])}
                package_name = self.package_name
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
                package_name = self.package_name
                self._release = {"version": version, "notes": notes[:5000],
                                 "bundle": f"{base}/{package_name}",
                                 "checksum": f"{base}/{package_name}.sha256", "size": 0,
                                 "filename": package_name}
            if self._version(version) <= self._version(self.version):
                self._clear_pending()
                self._report(status="current", version=None, notes="", percent=0, required=False,
                             message="", detail="")
                self._initial_check = False
                self._pending_from_previous_run = False
                return
            required = bool(initial or (self._pending_from_previous_run and self._pending_version == version)
                            or not self._visible)
            self._save_pending(version, self._release["notes"])
            next_status = "preparing" if previous_status == "preparing" else "available"
            self._report(status=next_status, version=version, notes=self._release["notes"], percent=0,
                         required=required, message="", detail="")
            self._initial_check = False
            self._pending_from_previous_run = False
        except Exception as error:
            if not background:
                self._report(status="error", message="Não consegui verificar atualizações agora. Confira sua conexão e tente novamente.",
                             detail=str(error)[:500])

    def start(self):
        with self._lock:
            if self._state["status"] in {"preparing", "downloading", "installing", "ready"}:
                return
            self._state.update(status="preparing", percent=0, message="Conectando à release do Hookcut…")
            if not self._release:
                self._state.update(message="Verificando a versão mais recente…")
        threading.Thread(target=self._download_and_apply, name="HookcutUpdateInstall", daemon=True).start()

    def _download_and_apply(self):
        try:
            if not self._release:
                self._check(background=True)
            release = self._release
            if not release or self._version(release["version"]) <= self._version(self.version):
                raise RuntimeError("Não há uma atualização nova disponível.")
            self._report(status="downloading", percent=0, message="Baixando a atualização…")
            temp = Path(tempfile.mkdtemp(prefix="hookcut-update-"))
            archive = temp / release.get("filename", "Hookcut-Update.zip")
            digest = self._download_asset(release["bundle"], archive, release.get("size", 0))
            checksum_text = self._read(release["checksum"]).decode("ascii", "replace")
            expected = checksum_text.split()[0].strip().lower()
            if len(expected) != 64 or digest != expected:
                raise RuntimeError("A verificação de integridade da atualização falhou.")
            self._report(status="installing", percent=100, message="Verificando e aplicando os arquivos…")
            if self.frozen:
                updates = self.root / "hookcut-updates"
                updates.mkdir(parents=True, exist_ok=True)
                staged = updates / ("Hookcut-Setup.exe" if self.installed else "Hookcut.new.exe")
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

        wait_for_exit = f'''Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
Set svc = GetObject("winmgmts:\\\\.\\root\\cimv2")
Do
  Set procs = svc.ExecQuery("SELECT * FROM Win32_Process WHERE ProcessId = {int(process_id)}")
  If procs.Count = 0 Then Exit Do
  WScript.Sleep 250
Loop
'''
        if self.installed:
            script = wait_for_exit + f'''setup = {quote(staged)}
target = {quote(target)}
result = sh.Run(Chr(34) & setup & Chr(34) & " /S", 0, True)
If result <> 0 Then
  MsgBox "O instalador do Hookcut falhou. Codigo: " & result, 16, "Hookcut"
  WScript.Quit result
End If
fso.DeleteFile setup, True
sh.Run Chr(34) & target & Chr(34), 1, False
'''
        else:
            script = wait_for_exit + f'''
target = {quote(target)}
staged = {quote(staged)}
backup = target & ".old"
On Error Resume Next
If fso.FileExists(backup) Then fso.DeleteFile backup, True
For attempt = 1 To 80
  Err.Clear
  fso.MoveFile target, backup
  If Err.Number = 0 Then Exit For
  If attempt = 80 Then WScript.Quit 2
  WScript.Sleep 250
Next
If Err.Number <> 0 Then WScript.Quit 2
Err.Clear
fso.MoveFile staged, target
If Err.Number <> 0 Then
  Err.Clear
  fso.MoveFile backup, target
  WScript.Quit 3
End If
fso.DeleteFile backup, True
Set processEnv = sh.Environment("PROCESS")
processEnv("PYINSTALLER_RESET_ENVIRONMENT") = "1"
sh.Run Chr(34) & target & Chr(34), 0, False
'''
        helper = Path(tempfile.gettempdir()) / f"Hookcut-ApplyUpdate-{process_id}.vbs"
        helper.write_text(script, encoding="utf-16")
        return helper
