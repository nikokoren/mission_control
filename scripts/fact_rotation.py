"""Durable, exposure-aware trivia decks. No state is changed by a preview."""
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import random
import tempfile

from facts import fact_pools

HOLD_SECONDS = 2 * 3600
STATE_PATH = "boosters/_facts.json"


def fact_id(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _draw(state, key, texts):
    catalog = {fact_id(text): text for text in texts}
    deck = state["pools"].setdefault(key, {"known": [], "remaining": [], "cycle": 0, "last": None})
    remaining = [i for i in deck["remaining"] if i in catalog]
    added = sorted(set(catalog) - set(deck["known"]))
    random.Random(f"{key}|added|{deck['cycle']}").shuffle(added)
    remaining.extend(added)
    if not remaining:
        deck["cycle"] += 1
        remaining = sorted(catalog)
        random.Random(f"{key}|{deck['cycle']}").shuffle(remaining)
    if len(remaining) > 1 and remaining[0] == deck["last"]:
        remaining[0], remaining[1] = remaining[1], remaining[0]
    chosen = remaining.pop(0)
    deck.update(known=sorted(catalog), remaining=remaining, last=chosen)
    return chosen, catalog[chosen]


class FactRotation:
    def __init__(self, path=STATE_PATH):
        self.path = Path(path)
        self.state = {"version": 1, "pools": {}, "current": None, "next_kind": "family"}
        if self.path.exists():
            self.state = json.loads(self.path.read_text())
            self._validate()
        self.pending = None
        self.text = None

    def _validate(self):
        s = self.state
        if not isinstance(s, dict) or s.get("version") != 1:
            raise ValueError("Unsupported fact history")
        if not isinstance(s.get("pools"), dict) or s.get("next_kind") not in ("family", "general"):
            raise ValueError("Invalid fact history")
        for deck in s["pools"].values():
            if not isinstance(deck, dict):
                raise ValueError("Invalid fact deck")
            for key in ("known", "remaining"):
                entries = deck.get(key)
                if not isinstance(entries, list) or not all(isinstance(i, str) for i in entries):
                    raise ValueError("Invalid fact IDs")
                if len(set(entries)) != len(entries):
                    raise ValueError("Duplicate fact IDs")
            if not isinstance(deck.get("cycle"), int) or deck["cycle"] < 0:
                raise ValueError("Invalid fact cycle")
            if deck.get("last") is not None and not isinstance(deck["last"], str):
                raise ValueError("Invalid previous fact")
        current = s.get("current")
        if current is None:
            return
        if not isinstance(current, dict) or not all(
                isinstance(current.get(key), str) for key in ("id", "pool", "mission")):
            raise ValueError("Invalid current fact")
        since = current.get("since")
        if not isinstance(since, (int, float)) or not math.isfinite(since):
            raise ValueError("Invalid fact timestamp")

    def propose(self, rocket_name, mission, now):
        family, specific, general = fact_pools(rocket_name)
        catalog = {fact_id(text): text for text in specific + general}
        pending = copy.deepcopy(self.state)
        current = pending.get("current")
        if current and current["mission"] == mission and current["id"] in catalog and 0 <= now - current["since"] < HOLD_SECONDS:
            self.text = catalog[current["id"]]
        else:
            use_family = bool(specific) and pending["next_kind"] == "family"
            key = "family:" + family if use_family else "general"
            chosen, self.text = _draw(pending, key, specific if use_family else general)
            pending["current"] = {"id": chosen, "pool": key, "mission": mission, "since": now}
            pending["next_kind"] = "general" if use_family else "family"
        self.pending = pending
        return self.text

    def publish(self, payload):
        """Consume only a candidate emitted in this mission's trivia slots.

        Call after launch.json is successfully written (or already matches).
        The workflow commits it and this history in the same data commit.
        """
        visible = any(value == "DID YOU KNOW?" and payload.get(key[:-6] + "_text") == self.text
                      for key, value in payload.items() if key.endswith("_label"))
        if self.pending is None or not visible or self.pending == self.state:
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".facts-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(self.pending, f, separators=(",", ":"), sort_keys=True)
                f.write("\n")
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        self.state = copy.deepcopy(self.pending)
        return True
