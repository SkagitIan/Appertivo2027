"""Stable, versioned keys for workflow caches."""

import hashlib
import json


CACHE_KEY_VERSION = 1


def cache_digest(namespace, version, *parts):
    """Return a deterministic digest for one provider/cache input."""
    payload = {
        "cache_key_version": CACHE_KEY_VERSION,
        "namespace": namespace,
        "prompt_or_data_version": version,
        "parts": parts,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
