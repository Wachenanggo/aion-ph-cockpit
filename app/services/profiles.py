"""Philippine vehicle profiles and automatic detection.

A profile describes equipment (what is physically fitted) and the picture to show.
It never grants remote control: that comes only from the car's own capability list
(see feature_registry and command_policy).

Detection uses only the model name GAC returns in the vehicle list. GAC does not
return the trim, so an AION V is detected as a model, and the Elite or Premium
variant needs a manual choice unless the model text itself names it.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

PROFILE_DIR = Path(__file__).resolve().parent.parent / "vehicle_profiles"
PROFILE_IDS = ("aion_ut_ph", "aion_v_elite_ph", "aion_v_premium_ph")
MANUAL_MESSAGE = "Vehicle identification requires manual selection."


@lru_cache(maxsize=1)
def load_profiles() -> dict[str, dict[str, Any]]:
    profiles = {}
    for pid in PROFILE_IDS:
        data = json.loads((PROFILE_DIR / f"{pid}.json").read_text(encoding="utf-8"))
        if data.get("id") != pid:
            raise ValueError(f"profile {pid} has a mismatched id")
        profiles[pid] = data
    return profiles


def profile_summaries() -> list[dict[str, Any]]:
    return [{"id": p["id"], "model": p["model"], "variant": p["variant"], "market": p["market"],
             "body": p["body"], "image": p["image"]} for p in load_profiles().values()]


def get_profile(pid: Any) -> dict[str, Any] | None:
    return load_profiles().get(pid) if isinstance(pid, str) else None


def detect(model: str | None) -> dict[str, Any]:
    """Which profile the GAC model name identifies, and how sure that is.

    confidence: "model_and_variant" (one profile matches), "model_only" (the model matches
    several variants), or "none". Only "model_and_variant" sets ``profile``.
    """
    text = (model or "").strip().casefold()
    by_model = [p for p in load_profiles().values()
                if text and any(re.search(pat, text) for pat in p["match"]["model_patterns"])]
    if not by_model:
        return {"profile": None, "candidates": [], "confidence": "none", "reported_model": model,
                "message": MANUAL_MESSAGE}
    if len(by_model) == 1:
        return {"profile": by_model[0]["id"], "candidates": [by_model[0]["id"]], "confidence": "model_and_variant",
                "reported_model": model, "message": f"Detected from the model GAC reports ({model})."}
    by_variant = [p for p in by_model if any(re.search(pat, text) for pat in p["match"]["variant_patterns"])]
    if len(by_variant) == 1:
        return {"profile": by_variant[0]["id"], "candidates": [by_variant[0]["id"]],
                "confidence": "model_and_variant", "reported_model": model,
                "message": f"Detected from the model GAC reports ({model})."}
    return {"profile": None, "candidates": [p["id"] for p in by_model], "confidence": "model_only",
            "reported_model": model,
            "message": f"GAC reports {model} but not the trim. {MANUAL_MESSAGE}"}
