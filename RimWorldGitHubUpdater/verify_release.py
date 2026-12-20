"""Offline file consistency check. This is not a publisher signature or a malware scan."""
import hashlib
import os
import stat
from pathlib import Path


def linked(path):
    return path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def verify(root):
    base = Path(root)
    manifest = base / "SHA256SUMS.txt"
    if linked(manifest):
        raise ValueError(manifest.name)
    expected = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, sep, name = line.partition("  ")
        if (not sep or len(digest) != 64 or not name or name in expected
                or "\\" in name or ":" in name or any(i in ("", ".", "..") for i in name.split("/"))
                or name.split("/")[0].casefold() == "userdata"):
            raise ValueError(manifest.name)
        expected[name] = digest
    if not {"updater.pyw", "updater_core.py", "Run-Updater.cmd", "verify_release.py"} <= expected.keys():
        raise ValueError(manifest.name)
    def fail(error):
        raise error
    for parent, dirs, files in os.walk(base, onerror=fail):
        folder = Path(parent)
        for d in dirs.copy():
            if (folder == base and d.casefold() == "userdata") or d == "__pycache__":
                dirs.remove(d)
            elif linked(folder / d):
                raise ValueError(str((folder / d).relative_to(base)))
        for f in files:
            path = folder / f
            key = path.relative_to(base).as_posix()
            if key not in expected:
                if path.suffix.casefold() in {".exe", ".dll", ".pyd", ".py", ".pyw", ".cmd", ".bat", ".pth", "._pth", ".js", ".vbs", ".ps1", ".scr", ".com", ".pyc"}:
                    raise ValueError(key)
                continue
            if linked(path) or not path.is_file():
                raise ValueError(key)
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected.pop(key):
                    raise ValueError(key)
    if expected:
        raise ValueError(next(iter(expected)))


if __name__ == "__main__":
    verify(Path(__file__).resolve().parent)
    print("All listed files match SHA256SUMS.txt")
