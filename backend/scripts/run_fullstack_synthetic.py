"""Run the real API with disposable local storage and unavailable provider stand-ins.

Only external source functions are replaced. No synthetic source is marked
reviewed, published, or authoritative. Use for localhost acceptance only.
"""
from __future__ import annotations

import base64
import json
import os
from importlib import import_module
from pathlib import Path

import uvicorn
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

import routers.verify as verify
from services.supabase import reset_supabase_for_tests

db = Path(os.environ["PT_FULLSTACK_DB"])
reset_supabase_for_tests(db)
if os.environ.get("PT_ENABLE_DISPOSABLE_SIGNING") == "1":
    key = Ed25519PrivateKey.generate()
    os.environ["PHARMATRACE_REPORT_SIGNING_KEY_B64"] = base64.b64encode(
        key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())).decode()
    os.environ["PHARMATRACE_REPORT_KEY_ID"] = "synthetic-session-signer"
    os.environ["PHARMATRACE_REPORT_TRUSTED_KEYS_JSON"] = json.dumps({
        "synthetic-session-signer": base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
    })


async def no_ndc(*args, **kwargs):
    return None


async def no_drug(*args, **kwargs):
    return None


async def unresolved(*args, **kwargs):
    return {"source": "unresolved"}


async def no_recalls(*args, **kwargs):
    return []


async def unavailable_regulator(*args, **kwargs):
    return {"available": False, "has_cdsco_recall": False}


async def no_shortage(*args, **kwargs):
    return {"in_shortage": False}


async def no_label(*args, **kwargs):
    return None


async def no_serial(*args, **kwargs):
    return {"verified": None, "available": False}


async def no_cold_chain(*args, **kwargs):
    return {"available": False}


for name, fn in {
    "lookup_by_ndc": no_ndc,
    "lookup_indian_drug": no_drug,
    "resolve_drug_name": unresolved,
    "check_recalls": no_recalls,
    "check_cdsco_recall": unavailable_regulator,
    "check_drug_shortage": no_shortage,
    "get_drug_label": no_label,
    "verify_serialized_package": no_serial,
    "check_cold_chain": no_cold_chain,
}.items():
    if hasattr(verify, name):
        setattr(verify, name, fn)

main = import_module("main")  # Import router objects after provider stand-ins are set.


if __name__ == "__main__":
    uvicorn.run(main.app, host="127.0.0.1", port=int(os.environ.get("PT_FULLSTACK_PORT", "8008")))
