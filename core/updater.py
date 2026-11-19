"""Automatic GitHub Releases updater supporting both public and private repositories."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from core.version import APP_VERSION, EXE_ASSET_NAME, GITHUB_REPO, is_newer_version


@dataclass
class UpdateInfo:
    """Metadata returned by checking GitHub Releases."""

    current_version: str
    latest_version: str
    tag_name: str
    release_url: str
    notes: str = ""
    asset_name: str = ""
    asset_api_url: str = ""
    asset_download_url: str = ""
    asset_size: int = 0
    is_update_available: bool = False
    auth_source: str = "public"
    error: str = ""


def resolve_github_token(configured_token: str = "") -> tuple[str, str]:
    """Resolve GitHub token from config, env var, or local signed-in `gh` CLI (silent)."""
    tok = (configured_token or "").strip()
    if tok:
        return tok, "config"

    for env_key in ("GITHUB_TOKEN", "GH_TOKEN"):
        env_tok = os.environ.get(env_key, "").strip()
        if env_tok:
            return env_tok, "env"

    gh_exe = shutil.which("gh")
    if gh_exe:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        try:
            res = subprocess.run(
                [gh_exe, "auth", "token"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=3.0,
                check=False,
                creationflags=creationflags,
            )
            if res.returncode == 0:
                cli_tok = res.stdout.decode("utf-8", errors="ignore").strip()
                if cli_tok:
                    return cli_tok, "gh-cli"
        except Exception:
            pass

    return "", "public"


def _github_headers(token: str = "", accept: str = "application/vnd.github+json") -> dict[str, str]:
    headers = {
        "Accept": accept,
        "User-Agent": f"Discord-RPC-Android/{APP_VERSION}",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def check_for_updates(
    *,
    current_version: str = APP_VERSION,
    repo: str = GITHUB_REPO,
    github_token: str = "",
    asset_name: str = EXE_ASSET_NAME,
    timeout: float = 8.0,
) -> UpdateInfo:
    """Check GitHub Releases for a newer version of Discord-RPC-Android."""
    token, auth_source = resolve_github_token(github_token)
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(url, headers=_github_headers(token))

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 404) and not token:
            msg = (
                "GitHub repository is private. Please sign in via `gh auth login` "
                "or enter a GitHub Token in Updates to check automatically."
            )
        else:
            msg = f"Failed to check for updates (HTTP {exc.code})."
        return UpdateInfo(
            current_version=current_version,
            latest_version=current_version,
            tag_name=f"v{current_version}",
            release_url=f"https://github.com/{repo}/releases",
            auth_source=auth_source,
            error=msg,
        )
    except Exception as exc:
        return UpdateInfo(
            current_version=current_version,
            latest_version=current_version,
            tag_name=f"v{current_version}",
            release_url=f"https://github.com/{repo}/releases",
            auth_source=auth_source,
            error=f"Update server connection error: {exc}",
        )

    tag = str(data.get("tag_name") or "").strip()
    latest_ver = tag.lstrip("vV") or current_version
    release_url = str(data.get("html_url") or f"https://github.com/{repo}/releases")
    notes = str(data.get("body") or "").strip()

    chosen_asset: dict = {}
    for asset in data.get("assets") or []:
        name = str(asset.get("name") or "")
        if name.lower() == asset_name.lower() or name.lower().endswith(".exe"):
            chosen_asset = asset
            if name.lower() == asset_name.lower():
                break

    return UpdateInfo(
        current_version=current_version,
        latest_version=latest_ver,
        tag_name=tag or f"v{latest_ver}",
        release_url=release_url,
        notes=notes,
        asset_name=str(chosen_asset.get("name") or ""),
        asset_api_url=str(chosen_asset.get("url") or ""),
        asset_download_url=str(chosen_asset.get("browser_download_url") or ""),
        asset_size=int(chosen_asset.get("size") or 0),
        is_update_available=is_newer_version(tag or latest_ver, current_version),
        auth_source=auth_source,
    )


def download_update_asset(
    info: UpdateInfo,
    destination: Path,
    *,
    github_token: str = "",
    on_progress: Optional[Callable[[int, int], None]] = None,
    timeout: float = 60.0,
) -> Path:
    """Download the new release .exe with progress reporting and PE header verification."""
    token, _ = resolve_github_token(github_token)
    if token and info.asset_api_url:
        download_url = info.asset_api_url
        headers = _github_headers(token, accept="application/octet-stream")
    elif info.asset_download_url:
        download_url = info.asset_download_url
        headers = _github_headers(token, accept="application/octet-stream")
    else:
        raise ValueError("This release does not include an .exe asset.")

    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = destination.with_suffix(destination.suffix + ".part")

    req = urllib.request.Request(download_url, headers=headers)
    downloaded = 0
    total = info.asset_size

    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if not total:
            content_len = resp.headers.get("Content-Length")
            if content_len and content_len.isdigit():
                total = int(content_len)
        with tmp_path.open("wb") as handle:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                handle.write(chunk)
                downloaded += len(chunk)
                if on_progress is not None:
                    on_progress(downloaded, total)

    # Verify downloaded binary is a valid Windows PE executable
    with tmp_path.open("rb") as check_handle:
        magic = check_handle.read(2)
    if magic != b"MZ" or downloaded < 1_000_000:
        tmp_path.unlink(missing_ok=True)
        raise ValueError("Downloaded file is not a valid Windows .exe binary.")

    tmp_path.replace(destination)
    return destination


def launch_self_update_helper(
    new_exe: Path,
    current_exe: Path,
    *,
    pid: Optional[int] = None,
    relaunch_args: Optional[list[str]] = None,
) -> bool:
    """Spawn a silent PowerShell helper that swaps the running .exe after exit and relaunches it."""
    if sys.platform != "win32":
        return False

    wait_pid = pid if pid is not None else os.getpid()
    args_list = relaunch_args or []

    def _ps_esc(val: str) -> str:
        return val.replace("'", "''")

    arg_expr = ""
    if args_list:
        joined = ", ".join(f"'{_ps_esc(a)}'" for a in args_list)
        arg_expr = f" -ArgumentList @({joined})"

    script_path = Path(tempfile.gettempdir()) / f"discord_rpc_update_{wait_pid}.ps1"
    backup_exe = current_exe.with_suffix(".exe.bak")
    ps_code = f"""
$targetPid = {wait_pid}
for ($i = 0; $i -lt 60; $i++) {{
    if (-not (Get-Process -Id $targetPid -ErrorAction SilentlyContinue)) {{ break }}
    Start-Sleep -Milliseconds 300
}}
Start-Sleep -Milliseconds 400
$src = '{_ps_esc(str(new_exe))}'
$dst = '{_ps_esc(str(current_exe))}'
$bak = '{_ps_esc(str(backup_exe))}'
try {{
    if (Test-Path -LiteralPath $dst) {{
        Move-Item -LiteralPath $dst -Destination $bak -Force
    }}
    Move-Item -LiteralPath $src -Destination $dst -Force
    Remove-Item -LiteralPath $bak -Force -ErrorAction SilentlyContinue
}} catch {{
    if ((Test-Path -LiteralPath $bak) -and (-not (Test-Path -LiteralPath $dst))) {{
        Move-Item -LiteralPath $bak -Destination $dst -Force -ErrorAction SilentlyContinue
    }}
}}
Start-Process -FilePath $dst{arg_expr}
Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue
""".strip()

    script_path.write_text(ps_code, encoding="utf-8")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.Popen(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                str(script_path),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        return True
    except OSError:
        return False
