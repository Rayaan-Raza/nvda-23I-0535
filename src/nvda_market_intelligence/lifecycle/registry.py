"""File-based model store and active-model pointer (DECISIONS.md D-014).

Layout under MODEL_DIR (a named volume in Compose):

    versions/<model_version>/model.joblib    immutable once written
    versions/<model_version>/manifest.json   provenance; holds the artifact SHA-256
    active.json                              the serving pointer, replaced atomically
    history.jsonl                            append-only activation and rollback log

Rules:
* A version directory is never overwritten. Registering an existing version fails.
* Every load re-hashes the artifact and refuses it if the hash differs from the
  manifest. A pickle is never deserialized before its hash is verified.
* `active.json` is written to a temp file in the same directory and moved into
  place with `os.replace`, so readers see the old pointer or the new one, never
  a partial file.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import joblib

MODEL_FILENAME: Final = "model.joblib"
MANIFEST_FILENAME: Final = "manifest.json"
VERSION_PREFIX: Final = "nvda-v"
_VERSION_RE: Final = re.compile(rf"^{VERSION_PREFIX}(\d+)$")


class RegistryError(RuntimeError):
    """Invalid registry operation (overwrite, unknown version, nothing active)."""


class ModelIntegrityError(RuntimeError):
    """The artifact on disk does not match the hash recorded in its manifest."""


@dataclass(frozen=True, slots=True)
class LoadedModel:
    version: str
    model: Any
    manifest: dict[str, Any]
    path: Path


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _dump_json(obj: Any) -> str:
    return json.dumps(obj, indent=2, sort_keys=True) + "\n"


class ModelRegistry:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.versions_dir = self.root / "versions"
        self.active_path = self.root / "active.json"
        self.history_path = self.root / "history.jsonl"

    # ---- versions -----------------------------------------------------------------
    def list_versions(self) -> list[str]:
        if not self.versions_dir.is_dir():
            return []
        found = [
            p.name for p in self.versions_dir.iterdir() if p.is_dir() and _VERSION_RE.match(p.name)
        ]
        return sorted(found, key=lambda v: int(_VERSION_RE.match(v).group(1)))  # type: ignore[union-attr]

    def next_version(self) -> str:
        versions = self.list_versions()
        last = int(_VERSION_RE.match(versions[-1]).group(1)) if versions else 0  # type: ignore[union-attr]
        return f"{VERSION_PREFIX}{last + 1}"

    def version_dir(self, version: str) -> Path:
        if not _VERSION_RE.match(version):
            raise RegistryError(f"invalid model version {version!r}")
        return self.versions_dir / version

    def register(self, version: str, artifact: bytes, manifest: dict[str, Any]) -> Path:
        """Write a new immutable version. The manifest must carry the artifact's SHA-256."""
        final = self.version_dir(version)
        if final.exists():
            raise RegistryError(f"{version} already exists; versions are immutable")
        if manifest.get("model_version") != version:
            raise RegistryError("manifest model_version does not match")
        if manifest.get("model_sha256") != sha256_bytes(artifact):
            raise ModelIntegrityError("manifest model_sha256 does not match the artifact bytes")
        self.versions_dir.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{version}.", dir=self.versions_dir))
        try:
            (staging / MODEL_FILENAME).write_bytes(artifact)
            (staging / MANIFEST_FILENAME).write_text(
                _dump_json(manifest), encoding="utf-8", newline="\n"
            )
            staging.replace(final)
        except BaseException:
            for child in staging.glob("*"):
                child.unlink()
            staging.rmdir()
            raise
        return final

    def manifest(self, version: str) -> dict[str, Any]:
        path = self.version_dir(version) / MANIFEST_FILENAME
        if not path.is_file():
            raise RegistryError(f"unknown model version {version}")
        return json.loads(path.read_text(encoding="utf-8"))

    def verify(self, version: str) -> Path:
        manifest = self.manifest(version)
        path = self.version_dir(version) / MODEL_FILENAME
        if not path.is_file():
            raise ModelIntegrityError(f"{version}: artifact missing")
        actual = sha256_bytes(path.read_bytes())
        if actual != manifest["model_sha256"]:
            raise ModelIntegrityError(
                f"{version}: artifact sha256 {actual} != manifest {manifest['model_sha256']}"
            )
        return path

    def load(self, version: str) -> LoadedModel:
        path = self.verify(version)  # hash first, only then unpickle
        return LoadedModel(version, joblib.load(path), self.manifest(version), path)

    # ---- active pointer --------------------------------------------------------------
    def active(self) -> dict[str, Any] | None:
        if not self.active_path.is_file():
            return None
        return json.loads(self.active_path.read_text(encoding="utf-8"))

    def active_version(self) -> str | None:
        pointer = self.active()
        return None if pointer is None else pointer["model_version"]

    def activate(self, version: str, *, reason: str, action: str = "ACTIVATE") -> dict[str, Any]:
        """Point serving at `version` after verifying it loads. Returns the new pointer."""
        loaded = self.load(version)  # refuse a corrupt or unloadable artifact
        previous = self.active()
        pointer = {
            "model_version": version,
            "model_sha256": loaded.manifest["model_sha256"],
            "activated_at_utc": utc_now(),
            "previous_model_version": None if previous is None else previous["model_version"],
            "reason": reason,
        }
        _atomic_write_text(self.active_path, _dump_json(pointer))
        with self.history_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps({"action": action, **pointer}, sort_keys=True) + "\n")
        return pointer

    def rollback(self, *, reason: str) -> dict[str, Any]:
        pointer = self.active()
        if pointer is None or pointer["previous_model_version"] is None:
            raise RegistryError("no previous model to roll back to")
        return self.activate(pointer["previous_model_version"], reason=reason, action="ROLLBACK")

    def load_active(self) -> LoadedModel:
        version = self.active_version()
        if version is None:
            raise RegistryError("no active model")
        return self.load(version)
