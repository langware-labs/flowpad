import hashlib


def file_hash(file_path: str) -> str:
    """Calculate the SHA-256 hash of the file at the given path."""
    sha256_hash = hashlib.sha256()
    with open(file_path, "rb") as f:
        for byte_block in iter(lambda: f.read(4096), b""):
            sha256_hash.update(byte_block)
    return sha256_hash.hexdigest()
