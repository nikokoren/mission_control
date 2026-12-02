#!/usr/bin/env python3
"""
Builds launch.json for the mission control TRMNL plugin.

Reads upcoming.json and previous.json (fetched by the workflow), decides
which launch to show, builds the card text, and writes launch.json.

Run locally with:
    python3 scripts/update_launch.py
"""

import json
import os
import re
import sys
from datetime import datetime, timezone

from cards import (build_slots, dig, short_pad, is_placeholder, lead_booster,
                   real_serial, is_resolved, clip, strip_corporate,
                   is_iss_bound, destination_label, destination_explanation,
                   LG_BRIEF_BUDGET)
from history import get_booster_history, get_fleet, get_docking, get_pad_first_year
from facts import get_rocket_fact
from fact_rotation import FactRotation

# ============================================================
# config
# ============================================================

REPO_BASE = "https://raw.githubusercontent.com/nikokoren/mission_control/main"

# Image file key prefixes (no spaces). Used to decide if a _landed drawing exists.
# Keys that get a _landed drawing after a successful landing. A key listed
# here MUST have a <key>_landed.png in the repo, or the image 404s and the
# onerror fallback shows a rocket standing on a pad after it has already
# flown, which is worse than the empty pad. Add "zhuque3" and "neutron" here
# once their landed art exists; until then they correctly show empty.png.
# Variant art falls back to the family drawing before it falls back to
# generic. This is what lets you add a variant PNG later and have it picked
# up with no code change: draw atlasv_551_idle.png, commit it, done. Until
# then an Atlas V 551 quietly shows the plain Atlas V.
#
# Keys not listed here have no family drawing and go straight to generic.
BASE_KEY = {
    "falcon9_crew": "falcon9",
    "soyuz_crew":   "soyuz",
    "atlasv_551":   "atlasv",
    "atlasv_n22":   "atlasv",
    "ariane_62":    "ariane6",
    "ariane_64":    "ariane6",
    "ceres_2":      "ceres",
    "vulcan_vc0s": "vulcan",
    "vulcan_vc0l": "vulcan",
    "vulcan_vc2s": "vulcan",
    "vulcan_vc2l": "vulcan",
    "vulcan_vc4s": "vulcan",
    "vulcan_vc4l": "vulcan",
    "vulcan_vc6s": "vulcan",
    "vulcan_vc6l": "vulcan",
    "cz_5b":        "cz_5",
    "cz_6a":        "cz_6",
    "cz_6c":        "cz_6",
    "cz_7a":        "cz_7",
    # Any Long March without its own drawing falls back to the generic
    # Long March silhouette, which is much closer than the question-mark
    # rocket. cz_classic is itself undrawn, so today these still reach
    # generic; drawing cz_classic once would improve every one of them.
    "cz_2c": "cz_classic", "cz_2d": "cz_classic", "cz_2f": "cz_classic",
    "cz_3a": "cz_classic", "cz_3b": "cz_classic", "cz_3c": "cz_classic",
    "cz_4b": "cz_classic", "cz_4c": "cz_classic", "cz_7":  "cz_classic",
    "cz_8":  "cz_classic", "cz_11": "cz_classic", "cz_12": "cz_classic",
}

LANDABLE_KEYS = ["falcon9", "falconheavy", "starship", "newglenn", "electron", "newshepard"]

# Fields that change every run. On their own they force a write only while
# the screen shows them -- see displayed_countdowns().
VOLATILE_FIELDS = ["countdown", "next_countdown", "footer_countdown"]

# --- the TRMNL X footer: what happens next, once the launch is over ---
# A next launch is promoted only with timing worth counting down to. LL2's
# net_precision says how much of the NET is real: a month- or quarter-
# precision NET is a placeholder, and a running T- to it would be a stale
# countdown dressed up as a live one. A launch on Hold has a NET that is not
# moving with the clock either.
FOOTER_PRECISIONS = ("SEC", "MIN", "HR")
FOOTER_STATUSES = ("Go", "TBC", "TBD")
# A failed or partly failed launch will not keep its docking appointment,
# whatever the schedule still says.
NO_DOCKING_STATUSES = ("Failure", "Partial Failure")
STATION_SHORT = {"International Space Station": "ISS"}

# --- how long each launch holds the screen ---
IMMINENT_HOURS = 1.5   # next launch this close always wins
FRESH_HOURS = 4.0      # a result holds the screen at least this long
QUIET_HOURS = 12.0      # if the next launch is further off than this, keep showing the result
STALE_HOURS = 16.0     # but never show a result older than this

# Stateless previews retain the old clock-based selector. Production main()
# uses FactRotation with a two-hour hold and persistent, exposure-aware decks.
PREVIEW_FACT_ROTATE_HOURS = 6


# ============================================================
# helpers
# ============================================================

def normalize_org_name(name):
    replacements = {
        "China Aerospace Science and Technology Corporation": "CASC",
        "National Aeronautics and Space Administration": "NASA",
        "Space Exploration Technologies": "SpaceX",
        "United Launch Alliance": "ULA",
        "Rocket Lab Ltd": "Rocket Lab",
        "European Space Agency": "ESA",
        "Indian Space Research Organisation": "ISRO",
        "Japan Aerospace Exploration Agency": "JAXA",
        "Russian Federal Space Agency (ROSCOSMOS)": "Roscosmos",
        "Isar Aerospace": "Isar Aerospace",
        "Indian Space Research Organization": "ISRO",
    }
    for old, new in replacements.items():
        if old in name:
            return new
    return strip_corporate(name)


def one_line(text):
    """Collapse every run of whitespace to one space. Replacing only newlines
    let a stray carriage return through to the screen."""
    return re.sub(r"\s+", " ", text or "").strip()


def load_json(filename):
    try:
        with open(filename) as f:
            data = json.load(f)
            if "detail" in data:
                print(f"Warning: API returned an error in {filename}: {data.get('detail')}")
                return None
            if not data.get("results"):
                print(f"Warning: no results in {filename}")
                return None
            return data["results"]
    except Exception as e:
        print(f"Error loading {filename}: {e}")
        return None


ROCKETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "rockets")

# Drawings are mostly PNG, but a handful were exported as JPEG. The filename
# on disk is the only source of truth for the extension, so resolve it here
# rather than hardcoding ".png" and emitting a URL that 404s into the
# generic fallback. PNG wins if a key somehow has both.
IMAGE_EXTS = (".png", ".jpg", ".jpeg")


def _rocket_files():
    """stem -> filename for everything in rockets/, PNG preferred."""
    index = {}
    try:
        names = sorted(os.listdir(ROCKETS_DIR))
    except OSError as e:
        print(f"Warning: could not read {ROCKETS_DIR}: {e}")
        return index
    for name in names:
        stem, ext = os.path.splitext(name)
        if ext.lower() not in IMAGE_EXTS:
            continue
        if stem in index and not index[stem].lower().endswith(".png"):
            index[stem] = name
        elif stem not in index:
            index[stem] = name
    return index


ROCKET_FILES = _rocket_files()


def rocket_image_path(stem):
    """rockets/<stem>.<ext> for a drawing that exists, else ""."""
    name = ROCKET_FILES.get(stem)
    return f"rockets/{name}" if name else ""


def parse_time(t_str):
    """Parse an API timestamp. Returns None instead of raising on bad input."""
    if not t_str:
        return None
    try:
        dt = datetime.fromisoformat(str(t_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        print(f"Warning: could not parse timestamp {t_str!r}")
        return None


def get_countdown(dt_event, now=None):
    now = now or datetime.now(timezone.utc)
    diff = dt_event - now
    total = int(abs(diff.total_seconds()))
    hours, rem = divmod(total, 3600)
    minutes, _ = divmod(rem, 60)
    sign = "T-" if diff.total_seconds() >= 0 else "T+"
    return f"{sign} {hours:02}h {minutes:02}m"


def get_rocket_image_url(rocket_name, status, landing_success, mission_type, mission_name, repo_url):
    r = (rocket_name or "").lower()
    m_type = str(mission_type).lower()
    m_name = str(mission_name).lower()

    key = "generic"
    if rocket_name == "generic":
        key = "generic"
    else:
        if "falcon 9" in r:
            if "human" in m_type or "crew" in m_name or "axiom" in m_name or "polaris" in m_name:
                key = "falcon9_crew"
            else:
                key = "falcon9"
        elif "falcon heavy" in r: key = "falconheavy"
        elif "starship" in r: key = "starship"
        elif "sls" in r: key = "sls"
        elif "artemis" in r: key = "sls"
        elif "new glenn" in r: key = "newglenn"
        elif "delta iv heavy" in r: key = "delta4"
        elif "long march 5b" in r: key = "cz_5b"
        elif "long march 5" in r: key = "cz_5"
        elif "long march 12" in r: key = "cz_12"
        elif "lvm3" in r: key = "lvm3"
        elif "ariane 64" in r: key = "ariane_64"
        elif "vulcan" in r:
            # ULA names Vulcan by booster count and fairing length: VC2S,
            # VC4L and so on. The digit is the number of solid boosters
            # (0, 2, 4 or 6) and the letter is the fairing, S standard or
            # L long. Both are visible and the long fairing is about 6m
            # taller, which matters for a drawing meant to show scale.
            m = re.search(r"vc\s*([0246])\s*([sl])?", r)
            if m:
                key = f"vulcan_vc{m.group(1)}{m.group(2) or 's'}"
            else:
                key = "vulcan"
        elif "atlas" in r:
            if "n22" in r: key = "atlasv_n22"
            elif "551" in r: key = "atlasv_551"
            else: key = "atlasv"
        elif "ariane 62" in r: key = "ariane_62"
        elif "ariane" in r: key = "ariane6"
        elif "soyuz" in r:
            # Crewed Soyuz carries the launch escape tower with its flared
            # stabiliser fins and stands roughly 5m taller than the Fregat
            # satellite configuration, so it is a genuinely different
            # silhouette rather than a detail. Same split as Falcon 9.
            # "soyuz ms" catches the spacecraft name in launches like
            # "Soyuz 2.1a | Soyuz MS-29" even when mission_type is unset.
            if "human" in m_type or "crew" in m_name or "soyuz ms" in m_name:
                key = "soyuz_crew"
            else:
                key = "soyuz"
        elif "h3" in r: key = "h3"
        elif "antares" in r: key = "antares"
        elif "delta" in r: key = "delta4"
        elif "long march 7a" in r: key = "cz_7a"
        elif "long march 7" in r: key = "cz_7"
        elif "long march 8" in r: key = "cz_8"
        elif "long march 6a" in r: key = "cz_6a"
        elif "long march 6c" in r: key = "cz_6c"
        elif "long march 6" in r: key = "cz_6"
        elif "long march 2f" in r: key = "cz_2f"
        elif "long march 2c" in r: key = "cz_2c"
        elif "long march 2d" in r: key = "cz_2d"
        elif "long march 3a" in r: key = "cz_3a"
        elif "long march 3b" in r: key = "cz_3b"
        elif "long march 3c" in r: key = "cz_3c"
        elif "long march 4b" in r: key = "cz_4b"
        elif "long march 4c" in r: key = "cz_4c"
        elif "long march 11" in r: key = "cz_11"
        elif "long march" in r: key = "cz_classic"

        # --- Chinese commercial vehicles ---
        # Checked before the generic fallbacks. Zhuque-3 must come before the
        # plain "zhuque" test or the reusable would be caught by the Zhuque-2
        # branch. LL2 uses both the Chinese and the western name for some of
        # these, so match either.
        elif "zhuque-3" in r or "zq-3" in r: key = "zhuque3"
        elif "zhuque" in r or "zq-2" in r: key = "zhuque2"
        elif "kinetica" in r or "lijian" in r: key = "kinetica1"
        elif "tianlong" in r: key = "tianlong3"
        elif "gravity-1" in r or "yinli" in r: key = "gravity1"

        elif "neutron" in r: key = "neutron"
        elif "electron" in r: key = "electron"
        elif "firefly" in r: key = "firefly"
        elif "minotaur" in r: key = "minotaur"
        elif "pslv" in r: key = "pslv"
        elif "vega" in r: key = "vega"
        elif "nuri" in r: key = "nuri"
        elif "ceres-2" in r: key = "ceres_2"
        elif "ceres" in r: key = "ceres"
        elif "hanbit" in r: key = "hanbitnano"
        elif "new shepard" in r: key = "newshepard"
        elif "spectrum" in r or "isar" in r: key = "spectrum"

    suffix = "_idle"
    if status in ("In Flight", "AWAITING CONFIRMATION"):
        suffix = "_ascent"
    elif status in ("Success", "Failure", "Partial Failure"):
        # An empty pad after launch is intentional: it shows the rocket is gone.
        # Match on the image key, not the API rocket name, or newglenn and
        # newshepard never match because of the space.
        if landing_success and any(key.startswith(p) for p in LANDABLE_KEYS):
            suffix = "_landed"
        else:
            key, suffix = "empty", ""

    # Resolve against the files actually in rockets/ so a JPEG drawing gets a
    # .jpg URL. A key with no drawing at all still emits a .png URL, which
    # 404s and lets the plugin's onerror walk to alt and then generic.
    path = rocket_image_path(f"{key}{suffix}") or f"rockets/{key}{suffix}.png"
    url = f"{repo_url}/{path}"

    # The family drawing for this key, if there is one and it is not the key
    # itself. Same suffix, so an ascent variant falls back to an ascent family
    # drawing rather than an idle one. Only emitted when the file exists;
    # an alt that 404s just wastes a hop before generic.
    base = BASE_KEY.get(key)
    alt = ""
    if base and base != key:
        base_path = rocket_image_path(f"{base}{suffix}")
        if base_path:
            alt = f"{repo_url}/{base_path}"
    return url, alt


# ============================================================
# per-launch processing
# ============================================================

def location_string(launch):
    """"SLC-40 @ Cape Canaveral SFS, USA": the FROM field, for the header
    and for the next launch in the footer alike."""
    pad_name = short_pad(dig(launch, "pad", "name", default="Unknown Pad"))
    if pad_name.isdigit():
        pad_name = f"Pad {pad_name}"
    loc_name = dig(launch, "pad", "location", "name", default="Unknown").split(",")[0].strip()
    country = dig(launch, "pad", "location", "country_code", default="")
    return f"{pad_name} @ {loc_name}, {country}" if country else f"{pad_name} @ {loc_name}"


def process_launch_data(launch, mode_override=None, with_history=False, candidates=None, fact_override=None):
    if not launch:
        return None

    target_dt = parse_time(launch.get("net"))
    if target_dt is None:
        print("Warning: launch has no usable NET time, skipping")
        return None

    now = datetime.now(timezone.utc)
    seconds_since_t0 = (now - target_dt).total_seconds()

    if not isinstance(launch.get("status"), dict):
        launch["status"] = {"abbrev": "TBD", "name": "TBD"}

    api_status = dig(launch, "status", "abbrev", default="TBD")
    final = api_status in ("Success", "Failure", "Partial Failure", "In Flight")

    # Work out the mode first so the AWAITING CONFIRMATION status change still
    # happens even when the caller passes a mode_override.
    if final:
        computed_mode = "POST_LAUNCH"
    elif seconds_since_t0 > 600:  # 10 minutes past T-0 with no result yet
        computed_mode = "POST_LAUNCH"
        launch["status"]["abbrev"] = "PENDING"
        launch["status"]["name"] = "AWAITING CONFIRMATION"
    else:
        computed_mode = "PRE_LAUNCH"

    mode = mode_override or computed_mode

    programs = launch.get("program") or []

    provider_raw = dig(launch, "launch_service_provider", "name", default="Unknown")
    provider = normalize_org_name(provider_raw)

    agency = ""
    agencies = dig(launch, "mission", "agencies", default=[]) or []
    if agencies:
        raw_agency = dig(agencies[0], "name", default="")
        if raw_agency and raw_agency != provider_raw:
            agency = normalize_org_name(raw_agency)

    desc = dig(launch, "mission", "description", default="") or ""
    description = ""
    if not is_placeholder(desc, launch.get("name", "")):
        description = clip(one_line(desc), 600)

    program_description = ""
    if programs:
        p_desc = dig(programs[0], "description", default="")
        if not is_placeholder(p_desc):
            program_description = clip(one_line(p_desc), 400)

    # A real mission patch is square by convention and fills a square box
    # nicely. The provider logo fallback is usually a wide wordmark, which
    # either distorts or shrinks to illegibility in the same box, so the
    # views need to know which one they were handed.
    image_url = ""
    image_is_patch = False
    patches = launch.get("mission_patches") or []
    if patches:
        image_url = dig(patches[0], "image_url", default="")
        image_is_patch = bool(image_url)
    if not image_url:
        image_url = dig(launch, "launch_service_provider", "logo_url", default="")
        image_is_patch = False

    location_str = location_string(launch)

    stage = {}
    s_list = dig(launch, "rocket", "launcher_stage", default=[]) or []
    if s_list:
        stage = s_list[0] or {}
    landing = dig(stage, "landing", default={}) or {}
    success = landing.get("success")

    rocket_name = dig(launch, "rocket", "configuration", "name", default="Unknown Rocket")
    launch_name = launch.get("name") or rocket_name

    fact_bucket = int(now.timestamp() // (PREVIEW_FACT_ROTATE_HOURS * 3600))
    fact_seed = str(launch.get("id") or launch_name)
    try:
        rocket_fact = fact_override if fact_override is not None else get_rocket_fact(rocket_name, fact_seed, fact_bucket)
    except Exception as e:
        print(f"Warning: fact generation failed for {rocket_name}: {e}")
        rocket_fact = "Rockets are cool."

    # --- booster career, cached so it costs nothing in the steady state ---
    #
    # A Falcon Heavy has three cores, not one. Fetch history for every one
    # of them -- each has its own independent flight record, cached
    # separately in history.py by serial -- and hand the CAREER/NEXT/RECORD
    # cards whichever core has flown the most. A brand new core paired with
    # a fifteen-flight side booster should tell the veteran's story, not
    # the new core's blank one.
    history = None
    fleet = None
    lead = lead_booster(launch) if with_history else None
    if lead:
        history = get_booster_history(real_serial(lead), dig(lead, "launcher", "flights") or 0)
        if history:
            fleet = get_fleet(dig(launch, "rocket", "configuration", "id"))

    # --- the two variable slots ---
    # Hours to this launch, used only to decide the rotation tier. Derived
    # here from the launch's own date rather than plumbed down from
    # choose_target, which computes it for a different purpose.
    hours_until = None
    try:
        hours_until = (target_dt - now).total_seconds() / 3600.0
    except (TypeError, NameError):
        pass

    # Hours since this launch, for post-launch rotation.
    hours_since = None
    try:
        hours_since = (now - target_dt).total_seconds() / 3600.0
    except (TypeError, NameError):
        pass

    # ISS-bound flights only: when does it actually arrive? One extra call,
    # and only where the answer can reach the screen. The docking card ranks
    # only post-launch, so asking before liftoff -- every 15 minutes for the
    # whole countdown of a crew or cargo flight, and again for the NEXT UP
    # launch whose cards are thrown away -- spent rate limit on nothing.
    #
    # Matched on the launch id, which every docking event carries, so a
    # flight with no spacecraft stage (Cygnus) still finds its arrival.
    docking = None
    if with_history and mode == "POST_LAUNCH":
        try:
            spacecraft = dig(launch, "rocket", "spacecraft_stage", "spacecraft",
                             "name", default="") or ""
            if is_iss_bound(launch) and (spacecraft or launch.get("id")):
                docking = get_docking(spacecraft, launch_id=launch.get("id"))
        except Exception as e:
            print(f"Warning: docking check skipped: {e}")

    # The year the pad first flew, for the scale of its lifetime total. One
    # call per pad ever, and only for the launch on screen.
    pad_first_year = None
    pad_name = dig(launch, "pad", "name", default="")
    if with_history and pad_name and "unknown" not in pad_name.lower():
        pad_first_year = get_pad_first_year(dig(launch, "pad", "id"), pad_name)

    slot_args = dict(history=history, fleet=fleet,
                     hours_until=hours_until, hours_since=hours_since,
                     docking=docking, pad_first_year=pad_first_year)
    # Qualify the original description before clipping. A short payload
    # detail or a sentence after program boilerplate can still make a brief.
    slot_a, slot_b = build_slots(launch, mode, desc, program_description,
                                 rocket_fact, **slot_args)

    # --- full views: destination panel and footer ---
    # The X shows the destination explanation in its sidebar and, after
    # launch, the next event in a footer, so its text slots skip both. It
    # also has room for a third slot. Both full views use longer briefs. Shared
    # slot_a_* / slot_b_* stay unchanged for mashups; each full view has
    # its own selection so its footer does not repeat a docking card.
    dest_explanation = destination_explanation(launch, now) or ""
    footer = choose_footer(launch, mode, docking, candidates or [], now)
    # Among OG views only full has a footer. Keep the shared mashup pair
    # intact, and omit its docking story from the full view's own cards.
    og_exclude = ["docking"] if footer.get("footer_kind") == "docking" else []
    og_a, og_b = build_slots(launch, mode, desc, program_description,
                               rocket_fact, exclude=og_exclude,
                               brief_budget=LG_BRIEF_BUDGET, **slot_args)
    lg_exclude = []
    if dest_explanation:
        lg_exclude.append("dest")
    if footer.get("footer_kind") == "docking":
        lg_exclude.append("docking")
    lg_a, lg_b, lg_c = build_slots(launch, mode, desc, program_description,
                                   rocket_fact, exclude=lg_exclude, lg=True,
                                   **slot_args)

    vis_status = dig(launch, "status", "abbrev", default="TBD")
    if vis_status == "PENDING":
        vis_status = "AWAITING CONFIRMATION"
    mission_type = dig(launch, "mission", "type", default="")

    # Same condition that picks the "_ascent" art below, exposed to the
    # templates so a view can anchor the drawing differently while the
    # rocket is genuinely in the air -- one source, so the two can't drift
    # out of sync the way the booster card's landing language just did.
    rocket_ascending = vis_status in ("In Flight", "AWAITING CONFIRMATION")

    vis_url, vis_alt = get_rocket_image_url(rocket_name, vis_status, success, mission_type, launch_name, REPO_BASE)
    generic_url, _ = get_rocket_image_url("generic", vis_status, success, mission_type, launch_name, REPO_BASE)

    date_ts = int(target_dt.timestamp())
    w_start = parse_time(launch.get("window_start"))
    w_end = parse_time(launch.get("window_end"))
    win_start_ts = int(w_start.timestamp()) if w_start else date_ts
    win_end_ts = int(w_end.timestamp()) if w_end else date_ts

    # LL2 uses the literal string "Unknown" for an unknown orbit, which is
    # noise in a one line sidebar field. Fall back to the destination we do
    # know something about, or nothing at all.
    orbit_name = dig(launch, "mission", "orbit", "name", default="")
    if orbit_name.strip().lower() in ("", "unknown", "n/a", "tbd"):
        orbit_name = "TBD"

    m_name = launch_name.split(" | ")[-1]
    if "Unknown Payload" in m_name:
        m_name = rocket_name

    out = {
        "mode": mode,
        "name": m_name,
        "agency": agency,
        "provider": provider,
        "location_str": location_str,
        "date_ts": date_ts,
        "window_start_ts": win_start_ts,
        "window_end_ts": win_end_ts,
        "countdown": get_countdown(target_dt),
        "status": dig(launch, "status", "abbrev", default="TBD"),
        "image": image_url,
        "image_is_patch": image_is_patch,
        "rocket": rocket_name,
        "orbit": orbit_name,

        # The destination panel. destination is what the X shows as the name
        # (the station for an ISS-bound flight); orbit above is untouched.
        # An empty explanation means the panel drops the block entirely.
        "destination": destination_label(launch, orbit_name),
        "destination_explanation": dest_explanation,

        # new: the two variable slots
        "slot_a_label": slot_a["label"],
        "slot_a_text": slot_a["text"],
        "slot_b_label": slot_b["label"],
        "slot_b_text": slot_b["text"],

        # OG full view: two cards with the same brief budget as the X.
        "og_full_slot_a_label": og_a["label"],
        "og_full_slot_a_text": og_a["text"],
        "og_full_slot_b_label": og_b["label"],
        "og_full_slot_b_text": og_b["text"],

        # The TRMNL X's slots: without what its destination panel and
        # footer already show, and a third only for a card about this flight.
        "lg_slot_a_label": lg_a["label"],
        "lg_slot_a_text": lg_a["text"],
        "lg_slot_b_label": lg_b["label"],
        "lg_slot_b_text": lg_b["text"],
        "lg_slot_c_label": lg_c["label"],
        "lg_slot_c_text": lg_c["text"],

        "rocket_visual": vis_url,
        "rocket_visual_alt": vis_alt,
        "generic_visual": generic_url,
        "rocket_ascending": rocket_ascending,

        # kept so the current template keeps working until you swap it
        "description": description,
        "program_description": program_description,
        "rocket_fact": rocket_fact,
    }
    out.update(footer)
    return out


# ============================================================
# the footer: the next event, after launch
# ============================================================

def display_name(launch):
    """The mission half of an LL2 launch name, as the header shows it."""
    rocket_name = dig(launch, "rocket", "configuration", "name", default="Unknown Rocket")
    name = (launch.get("name") or rocket_name).split(" | ")[-1]
    return rocket_name if "Unknown Payload" in name else name


def countdown_time(launch, now):
    """
    The NET of a launch worth counting down to, or None: in the future,
    at a precision finer than a day, and not on hold or already resolved.
    A launch with no precision on record counts only if it is Go.
    """
    when = parse_time(launch.get("net"))
    if when is None or when <= now:
        return None
    status = dig(launch, "status", "abbrev", default="")
    if status not in FOOTER_STATUSES:
        return None
    precision = dig(launch, "net_precision", "abbrev", default="")
    if precision:
        if precision not in FOOTER_PRECISIONS:
            return None
    elif status != "Go":
        return None
    return when


def docking_footer(launch, docking, now):
    """
    The docking milestone for the launch on screen, or {}. Only a scheduled
    docking still ahead: LL2 records no docking status, so a time already
    past says nothing about whether the spacecraft arrived, and must not hold
    the footer.
    """
    if not docking or not is_iss_bound(launch):
        return {}
    if dig(launch, "status", "abbrev", default="") in NO_DOCKING_STATUSES:
        return {}
    ts = docking.get("docking_ts")
    craft = (docking.get("spacecraft") or "").strip()
    if not isinstance(ts, int) or not craft or craft == "The spacecraft":
        return {}
    when = datetime.fromtimestamp(ts, timezone.utc)
    if when <= now:
        return {}
    station = docking.get("station") or "International Space Station"
    port = (docking.get("port") or "").strip()
    return {
        "footer_kind": "docking",
        "footer_label": "NEXT MILESTONE \u00b7 DOCKING",
        "footer_title": f"{craft} \u2192 {STATION_SHORT.get(station, station)}",
        "footer_detail": f"Docking port: {port}" if port else "",
        "footer_countdown": get_countdown(when, now),
        "footer_ts": ts,
        "footer_event_id": docking.get("event_id"),
        "footer_status": "",
        "footer_spacecraft": craft,
        "footer_port": port,
        "footer_station": station,
    }


def launch_footer(candidates, now):
    """The first candidate launch with real timing, or {}. Every field comes
    from that one launch, so a timer can never sit under another launch's
    rocket or provider."""
    for cand in candidates:
        when = countdown_time(cand or {}, now)
        if when is None:
            continue
        rocket = dig(cand, "rocket", "configuration", "name", default="") or ""
        provider = normalize_org_name(
            dig(cand, "launch_service_provider", "name", default="") or "")
        return {
            "footer_kind": "launch",
            "footer_label": "NEXT MISSION",
            "footer_title": display_name(cand),
            # Shown as BY / FROM, which the markup labels itself.
            "footer_detail": "",
            "footer_countdown": get_countdown(when, now),
            "footer_ts": int(when.timestamp()),
            "footer_event_id": cand.get("id") or "",
            "footer_status": dig(cand, "status", "abbrev", default=""),
            "footer_rocket": rocket,
            "footer_provider": provider,
            "footer_location": location_string(cand),
        }
    return {}


def choose_footer(launch, mode, docking, candidates, now):
    """
    What the X footer promotes once the launch on screen has flown, or {}
    for no footer. First match wins:

    1. a scheduled docking, still ahead, for this ISS-bound spacecraft
    2. the next launch with real timing
    3. nothing -- the footer and its row are removed

    Pre-launch there is never a footer: the header owns the countdown, and
    the footer is not a second schedule for the same mission. POST_LAUNCH
    covers in flight, awaiting confirmation and resolved alike, and none of
    them is taken as success.
    """
    if mode != "POST_LAUNCH":
        return {}
    return docking_footer(launch, docking, now) or launch_footer(candidates, now)


# ============================================================
# which launch gets the screen
# ============================================================

def choose_target(previous, upcoming, now):
    """
    First match wins. Returns (launch, mode, reason).

    1. Next launch is imminent            -> show it
    2. Previous launch is unresolved      -> hold the result
    3. Previous launch is still fresh     -> hold the result
    4. Next is far off, previous recent   -> hold the result
    5. Otherwise                          -> show the upcoming launch
    """
    if previous and not upcoming:
        return previous, "POST_LAUNCH", "only a previous launch is available"
    if upcoming and not previous:
        return upcoming, "PRE_LAUNCH", "only an upcoming launch is available"

    prev_dt = parse_time(previous.get("net"))
    next_dt = parse_time(upcoming.get("net"))
    if prev_dt is None:
        return upcoming, "PRE_LAUNCH", "previous launch had no usable time"
    if next_dt is None:
        return previous, "POST_LAUNCH", "upcoming launch had no usable time"

    hours_since = (now - prev_dt).total_seconds() / 3600
    hours_until = (next_dt - now).total_seconds() / 3600
    print(f"Decision input: {hours_since:.1f}h since previous, {hours_until:.1f}h until next")

    if hours_until <= IMMINENT_HOURS:
        return upcoming, "PRE_LAUNCH", "next launch is imminent"
    if not is_resolved(previous):
        return previous, "POST_LAUNCH", "previous launch has no confirmed result yet"
    if hours_since < FRESH_HOURS:
        return previous, "POST_LAUNCH", "previous launch is still fresh"
    if hours_until > QUIET_HOURS and hours_since < STALE_HOURS:
        return previous, "POST_LAUNCH", "next launch is a long way off"
    return upcoming, "PRE_LAUNCH", "counting down to the next launch"


def strip_volatile(d):
    return {k: v for k, v in (d or {}).items() if k not in VOLATILE_FIELDS}


def displayed_countdowns(d):
    """
    The volatile fields this payload puts on screen. TRMNL skips a new screen
    when a polled payload is unchanged, so any countdown on screen has to be
    written as it moves or it freezes on the device. Pre-launch that is the
    header's; post-launch it is the footer's, when there is a footer.
    """
    if d.get("mode") == "PRE_LAUNCH":
        return ["countdown"]
    if d.get("footer_kind"):
        return ["footer_countdown"]
    return []


def needs_write(old, new):
    """Write unless nothing that reaches the screen has changed."""
    if old is None or strip_volatile(old) != strip_volatile(new):
        return True
    return any(old.get(k) != new.get(k) for k in displayed_countdowns(new))


# ============================================================
# main
# ============================================================

def main():
    print("Loading launch data...")
    upcoming_results = load_json("upcoming.json")
    previous_results = load_json("previous.json")

    upcoming = upcoming_results[0] if upcoming_results else None
    previous = previous_results[0] if previous_results else None

    if not upcoming and not previous:
        print("Error: no valid launch data available")
        return 0

    now = datetime.now(timezone.utc)
    target, mode, reason = choose_target(previous, upcoming, now)
    print(f"Selected: {mode} because {reason}")

    # Launches that could follow the one on screen. Compared by id, not by
    # object: the same launch can arrive in both feeds.
    target_id = target.get("id")
    candidates = [u for u in (upcoming_results or [])
                  if u is not target and not (target_id and u.get("id") == target_id)]

    # Proposing is read-only. Only a fact emitted in this mission's cards
    # consumes its deck, after the payload is successfully written.
    rotation, fact = None, None
    try:
        rotation = FactRotation()
        fact = rotation.propose(dig(target, "rocket", "configuration", "name", default=""),
                                str(target.get("id") or target.get("name") or ""),
                                now.timestamp())
    except (OSError, ValueError, TypeError) as error:
        print(f"Warning: fact history unavailable; using stateless preview: {error}")
        rotation = None

    def publish_fact():
        if rotation:
            try:
                rotation.publish(output)
            except OSError as error:
                print(f"Warning: could not retain fact history: {error}")

    output = process_launch_data(target, mode, with_history=True, candidates=candidates,
                                 fact_override=fact)
    if not output:
        print("Error: failed to process launch data")
        return 0

    # Post-launch the display turns to NEXT UP, so we need the following launch.
    if mode == "POST_LAUNCH":
        follow = candidates[0] if candidates else None
        next_data = process_launch_data(follow, "PRE_LAUNCH")
        if next_data:
            output["next_name"] = next_data["name"]
            output["next_provider"] = next_data["provider"]
            output["next_rocket"] = next_data["rocket"]
            output["next_countdown"] = next_data["countdown"]
            output["next_status"] = next_data["status"]
            output["next_date_ts"] = next_data["date_ts"]
        else:
            print("Warning: could not build next launch data")

    # Skip writes that only move the countdown while we are post launch,
    # where the countdown is not displayed anyway.
    old = None
    if os.path.exists("launch.json"):
        try:
            with open("launch.json") as f:
                old = json.load(f)
        except Exception:
            old = None

    if not needs_write(old, output):
        print("Only an off-screen countdown moved. Leaving launch.json alone.")
        publish_fact()
        return 0
    if old is not None and strip_volatile(old) == strip_volatile(output):
        print("Only the countdown moved, but it is on screen so the display needs it.")

    print(f"Writing launch.json for {output['name']}...")
    with open("launch.json", "w") as f:
        json.dump(output, f, separators=(",", ":"))
    publish_fact()
    print("Done.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:
        # Leave the existing launch.json in place rather than failing the run.
        print(f"Error: unexpected failure: {e}")
        sys.exit(0)
