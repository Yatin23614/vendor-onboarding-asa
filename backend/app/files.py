"""File bytes, named by their sha256 (ADR-0003): uploaded PDFs, ELA pictures, registry snapshots.

A local folder by default (backend/var, the same layout as before). Set VO_FILES_URL=s3://bucket for
S3 or MinIO (VO_S3_ENDPOINT for MinIO's address). Content addressing means a resubmitted document is
stored once, and a key never changes meaning.

The database stores keys ("uploads/<sha>.pdf"), never bytes. Files are written before the database
transaction that refers to them, so a crash leaves at worst an unreferenced file, never a missing one.
"""

import hashlib
import os
from pathlib import Path


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class LocalFiles:
    def __init__(self, root: Path):
        self.root = root

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError(f"bad file key: {key}")
        return path

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".part")
            tmp.write_bytes(data)
            tmp.replace(path)  # never a half-written file under the real name

    def get(self, key: str) -> bytes | None:
        path = self._path(key)
        return path.read_bytes() if path.exists() else None

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def local_path(self, key: str) -> Path:
        return self._path(key)


class S3Files:
    def __init__(self, bucket: str, prefix: str = "", endpoint: str | None = None, cache: Path | None = None):
        import boto3

        self.bucket, self.prefix = bucket, prefix.strip("/")
        self.s3 = boto3.client("s3", endpoint_url=endpoint)
        self.cache = cache

    def _key(self, key: str) -> str:
        return f"{self.prefix}/{key}" if self.prefix else key

    def put(self, key: str, data: bytes) -> None:
        if not self.exists(key):
            self.s3.put_object(Bucket=self.bucket, Key=self._key(key), Body=data, ServerSideEncryption="AES256")

    def get(self, key: str) -> bytes | None:
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=self._key(key))["Body"].read()
        except self.s3.exceptions.NoSuchKey:
            return None

    def exists(self, key: str) -> bool:
        try:
            self.s3.head_object(Bucket=self.bucket, Key=self._key(key))
            return True
        except Exception:  # botocore raises a generic ClientError with a 404 inside
            return False

    def local_path(self, key: str) -> Path:
        """PDF and image libraries need a file on disk: keep a local copy (safe, keys never change meaning)."""
        path = self.cache / key
        if not path.exists():
            data = self.get(key)
            if data is None:
                raise FileNotFoundError(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return path


_store = None
_store_for = None


def store():
    from app import db

    config = (os.environ.get("VO_FILES_URL", ""), os.environ.get("VO_S3_ENDPOINT"), str(db.VAR))
    global _store, _store_for
    if _store is None or _store_for != config:
        url, endpoint, var = config
        if url.startswith("s3://"):
            bucket, _, prefix = url[5:].partition("/")
            _store = S3Files(bucket, prefix, endpoint, cache=Path(var) / "file_cache")
        else:
            _store = LocalFiles(Path(var))
        _store_for = config
    return _store


def put(data: bytes, folder: str, ext: str) -> str:
    """Store bytes; returns the key, e.g. 'uploads/<sha>.pdf'."""
    key = f"{folder}/{sha256(data)}.{ext}"
    store().put(key, data)
    return key


def get(key: str) -> bytes | None:
    return store().get(key)


def local_path(key: str) -> Path:
    """A path on disk for a key. Absolute paths (rows written before the file store) pass through."""
    if os.path.isabs(key):
        return Path(key)
    return store().local_path(key)
