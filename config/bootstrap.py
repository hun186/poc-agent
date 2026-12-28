# config/bootstrap.py
from __future__ import annotations
import os
from pathlib import Path
from typing import List, Tuple
from dotenv import dotenv_values

from config.report_evidence import REPORT_EVIDENCE_DEFAULTS

_BOOTSTRAPPED = False
_REPORT_EVIDENCE_STARTUP = None


def report_evidence_startup() -> tuple[Path, dict[str, str]] | None:
    """The exact local file used by this process and allowlisted source labels."""
    return _REPORT_EVIDENCE_STARTUP

def _project_root_from_here() -> Path:
    # .../poc-agent/config/bootstrap.py -> 專案根目錄（poc-agent）
    return Path(__file__).resolve().parents[1]

def bootstrap_env(
    env_key: str = "APP_ENV",
    default_env: str = "dev",
    project_root: Path | None = None,
    force: bool = False,
) -> Tuple[str, List[str]]:
    """
    只做一次：合併 env 檔並寫入 os.environ（不覆蓋已存在的 OS env）
    優先順序：OS env > .env.local > .env.{APP_ENV} > .env
    """
    global _BOOTSTRAPPED, _REPORT_EVIDENCE_STARTUP
    if _BOOTSTRAPPED and not force:
        return (os.getenv(env_key) or default_env).strip().lower(), []

    if force:
        _BOOTSTRAPPED = False
        
    env = (os.getenv(env_key) or default_env).strip().lower()
    project_root = project_root or _project_root_from_here()

    files = [
        project_root / ".env",
        project_root / f".env.{env}",
        project_root / ".env.local",
    ]

    merged: dict[str, str] = {}
    loaded: List[str] = []

    sources = {name: "default" for name in REPORT_EVIDENCE_DEFAULTS}
    for f, source in zip(files, ("base", "profile", "local")):
        if f.exists():
            values = {k: v for k, v in dotenv_values(f).items() if v is not None}
            merged.update(values)
            sources.update({name: source for name in sources if name in values})
            loaded.append(str(f))
    sources.update({name: "environment" for name in sources if name in os.environ})

    # 不覆蓋 OS env：正式環境用 Secret/環境變數注入優先
    for k, v in merged.items():
        if k not in os.environ:
            os.environ[k] = v

    # 若外部未提供 APP_ENV，至少回填成目前推導出的 env，
    # 讓後續模組（如 index_loader 讀 os.getenv("APP_ENV")）有一致值可用。
    if env_key not in os.environ and env:
        os.environ[env_key] = env

    _REPORT_EVIDENCE_STARTUP = (files[-1].absolute(), sources)
    _BOOTSTRAPPED = True
    print(f"config profile: {env} (selector only; not runtime mode)")
    print(f"config precedence: OS environment > .env.local > .env.{env} > .env")
    print(f"loaded env files:{loaded}")
    return env, loaded


def validate_required_env(keys: List[str]) -> None:
    missing = [k for k in keys if not (os.getenv(k) or "").strip()]
    if missing:
        raise RuntimeError("缺少必要環境變數：" + ", ".join(missing))


def mask_secret(v: str, keep: int = 3) -> str:
    if v is None:
        return ""
    s = str(v)
    if len(s) <= keep:
        return "*" * len(s)
    return s[:keep] + "*" * (len(s) - keep)
