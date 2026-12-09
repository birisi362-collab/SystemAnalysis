"""Fingerprint the backend source used by a running workbench."""
from hashlib import sha256
from pathlib import Path


def workbench_revision():
    root = Path(__file__).resolve().parent
    digest = sha256()
    for source in sorted(root.rglob('*.py')):
        digest.update(source.relative_to(root).as_posix().encode())
        digest.update(b'\0')
        digest.update(source.read_bytes())
        digest.update(b'\0')
    return digest.hexdigest()
