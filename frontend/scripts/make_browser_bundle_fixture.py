"""Create disposable, signed, explicitly partial bundle for browser acceptance."""
import base64
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat  # noqa: E402
from services.offline_bundle import create_bundle  # noqa: E402


def main(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    seed = os.urandom(32)
    public = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    now = datetime.now(timezone.utc)
    bundle = create_bundle(bundle_id="synthetic-browser-acceptance", sequence=1,
        created_at=(now - timedelta(hours=1)).isoformat(),
        expires_at=(now + timedelta(days=7)).isoformat(), jurisdiction="IN",
        coverage=[], records=[], signing_key_b64=base64.b64encode(seed).decode(),
        key_id="synthetic-browser-key")
    (directory / "bundle.json").write_text(json.dumps(bundle), encoding="utf-8")
    (directory / "trust.json").write_text(json.dumps({"synthetic-browser-key": base64.b64encode(public).decode()}), encoding="utf-8")
    print("Synthetic, empty-coverage browser bundle fixture written. No regulatory records or production key created.")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
