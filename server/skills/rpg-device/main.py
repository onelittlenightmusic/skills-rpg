#!/usr/bin/env python3
"""
Device <-> rpg-server monitor (rpg_generator / rpg_alarm).

Polls one skills-rpg device (GET /api/v1/state on the running rpg-server,
default port 7100, no auth) and mirrors it into the want's state, together with
the doors that device gates — a generator is only interesting because of the
door it powers, so the door travels with it.

The want may also hold an intent: "desired" says which way the device should be,
and chap is sent to make it so (POST /api/v1/control). This is a level, not an
edge — the want states what it wants and this script closes the gap whenever it
can. That matters because the want's fetchFrom fields are re-expanded from the
last output on every reconcile cycle, so a one-shot request written by the card
and cleared by this script could never survive; a standing intent can.

Who writes what, so the two never fight:
  desired            - the card (webhook). Never written here.
  attempted / error  - this script. Never written by the card.

When to act, so the game's event log does not fill with refusals:
  * desired differs from the intent last acted on -> a fresh instruction: act
    (and forget any earlier error).
  * same intent, previous attempt errored -> stay put; clicking again is what
    asks for a retry.
  * same intent, no error, but the world has drifted -> re-assert it.
  * blocked by another device -> never call: it would only be refused. The
    block lifting is itself a drift, so the intent lands on its own.

Args (JSON):
  stage_id    - skills-rpg stage id (e.g. "stage4")
  device_id   - device id within that stage (e.g. "generator")
  desired     - "on" | "off" | "" (optional; "" = observe only)
  attempted   - the intent this script last acted on (echoed back by the want)
  last_error  - the error from that attempt, if any (echoed back by the want)

stage_id or device_id missing/empty -> prints {} and exits (no-op).
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request

RPG_SERVER_URL = os.environ.get("RPG_SERVER_URL", "http://127.0.0.1:7100").rstrip("/")


def clean(val) -> str:
    """An unexpanded %{placeholder} means "the want has no value for this yet"."""
    v = str(val).strip()
    return "" if (v.startswith("%{") and v.endswith("}")) else v


def plain(text) -> str:
    """Text that survives being pasted into the want's argument template.

    The next poll's argument is built by substituting what we return here into
    "last_error":"%{error}" with no escaping, so one double quote makes JSON the
    skill cannot parse — and an unparseable argument makes it answer with
    nothing, which leaves the quote in place to break the poll after that. An
    error that says its own device id in quotes would therefore outlive its
    cause for good; the only way out was to delete the want. Straight quotes,
    backslashes and newlines go before any of that can start.
    """
    return str(text).replace('"', "'").replace("\\", "/").replace("\n", " ").strip()


# One snapshot serves every device. Under `serve` mode this process answers all
# the generators and alarms of a world, and they were each issuing the same
# argument-independent GET. The TTL sits just under the poll interval so a
# device still sees a change on the tick after it happens.
STATE_TTL_SECONDS = 1.5
_snapshot = {"at": 0.0, "data": None}

# Which readers were already running last time we looked, so coming alive can be
# told from having been alive. Per process, which is per board: a restart is
# allowed to say it again.
_was_on = {}


def read_state(force: bool = False):
    """The whole game state. Raises if rpg-server cannot be reached.

    force=True skips the cache — required after control(), where the point of
    the read is to observe the change we just caused. It also refreshes the
    shared snapshot, so the other devices see that change immediately.
    """
    now = time.monotonic()
    if not force and _snapshot["data"] is not None and now - _snapshot["at"] < STATE_TTL_SECONDS:
        return _snapshot["data"]
    with urllib.request.urlopen(f"{RPG_SERVER_URL}/api/v1/state", timeout=5) as resp:
        _snapshot["data"] = json.loads(resp.read().decode())
        _snapshot["at"] = now
    return _snapshot["data"]


def control(action: str, target: str) -> str:
    """chap performs an action. Returns "" on success, else the reason."""
    body = json.dumps({"actor": "chap", "action": action, "target": target}).encode()
    req = urllib.request.Request(
        f"{RPG_SERVER_URL}/api/v1/control",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            return f"HTTP {e.code}"
    except Exception as e:
        return f"cannot reach rpg-server: {e}"
    if data.get("ok"):
        return ""
    return data.get("reason") or "rejected"


def survey(state, stage_id, device_id):
    """The device, and every door it gates, as the card needs them."""
    stage = state.get("stages", {}).get(stage_id, {})
    device = stage.get("devices", {}).get(device_id)
    if device is None:
        return None

    devices = stage.get("devices", {})
    doors = stage.get("doors", {})

    blocked_by = device.get("blocked_by_device", "") or ""
    blocked = bool(devices.get(blocked_by, {}).get("on")) if blocked_by else False

    powers, blocks, gates = [], [], []
    for door_id, door in sorted(doors.items()):
        gated = False
        if door.get("requires_device") == device_id:
            powers.append(door_id)
            gated = True
        if door.get("blocked_by_device") == device_id:
            blocks.append(door_id)
            gated = True
        if gated:
            gates.append({
                "id": door_id,
                "open": bool(door.get("open")),
                "locked": bool(door.get("locked", True)),
            })

    # A reader is not switched by anybody: it runs while the city is in some
    # state, and the player is the only one who can put it there. So the card
    # carries two things the server worked out — `checks`, the parts of the
    # condition each answered on its own, and `need`, the one job outstanding —
    # and reproduces neither. Whatever kind of condition a new stage invents,
    # this passes it through unchanged.
    return {
        "on": bool(device.get("on")),
        "checks": device.get("checks") or [],
        "need": device.get("need") or "",
        "label": device.get("label") or device_id,
        "blocked_by": blocked_by,
        "blocked": blocked,
        "powers": powers,
        "blocks": blocks,
        "gates": gates,
        "stage_title": stage.get("title", ""),
    }


def observe(arg: dict) -> dict:
    stage_id = clean(arg.get("stage_id", ""))
    device_id = clean(arg.get("device_id", ""))
    desired = clean(arg.get("desired", "")).lower()
    attempted = clean(arg.get("attempted", "")).lower()
    last_error = clean(arg.get("last_error", ""))

    if not stage_id or not device_id:
        return {}

    try:
        state = read_state()
    except Exception as e:
        # Unreachable: say nothing about the device rather than guess at it.
        return {"error": plain(f"cannot reach rpg-server: {e}")}

    view = survey(state, stage_id, device_id)
    if view is None:
        return {
            "error": plain(f'unknown device "{device_id}" in "{stage_id}"'),
            "attempted": desired,
        }

    fresh_intent = desired != attempted

    # An error is carried forward so that a refused instruction is not retried
    # until the player asks again — which is only meaningful for an instruction.
    # An observation error describes a moment, and the observation just made is
    # the answer to whether that moment is still the case; carrying it forward
    # made it permanent instead. A reader has no intent at all, so `desired` and
    # `attempted` are both "" for its whole life and nothing would ever count as
    # fresh: one poll that landed while rpg-server was between worlds left every
    # reader on the board saying "unknown device" until the want was deleted.
    error = "" if (fresh_intent or desired not in ("on", "off")) else last_error

    act = (
        desired in ("on", "off")
        and desired != ("on" if view["on"] else "off")
        and not view["blocked"]
        and not (not fresh_intent and last_error)
    )

    if act:
        error = control("activate" if desired == "on" else "deactivate", device_id)
        try:
            view = survey(state := read_state(force=True), stage_id, device_id) or view
        except Exception:
            pass  # The act landed; the next poll will read the result.

    if error:
        summary = f"{desired}: {error}"
    elif view["blocked"]:
        summary = f'{view["label"]} is held by {view["blocked_by"]}'
    elif view["need"]:
        # The server's own sentence, in the imperative, naming the job that is
        # actually outstanding — not the whole condition. Written where the
        # condition lives, so it is right for kinds this script has never heard
        # of.
        summary = view["need"]
    elif view["checks"]:
        summary = f'{view["label"]} — powered'
    else:
        summary = f'{view["label"]} is {"on" if view["on"] else "off"}'

    # A word over the tile at the moment it comes alive.
    #
    # The card has said `on` all along, but only to somebody already looking at
    # it — and what turns a reader on happens somewhere else entirely, at the
    # Thing page or another want's field. So it speaks once, on the change, and
    # goes quiet: the canvas shows `say` when it changes and blanking it is how
    # the same sentence becomes sayable again.
    say = ""
    if view["on"] and not _was_on.get(device_id):
        say = "%s. The door is open." % (view["label"] or device_id)
    _was_on[device_id] = view["on"]

    return {
        **view,
        "attempted": desired,
        "error": plain(error),
        "summary": summary,
        "say": say,
    }


def parse_arg(raw) -> dict:
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}


def serve() -> None:
    """Answer jobs on stdin until it closes (MYWANT_MRS_SERVE=1).

    Starting an interpreter and importing urllib costs ~57ms; the observation
    itself costs a fraction of a millisecond. Staying alive is the whole point.
    """
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = parse_arg(line)
        args = req.get("args") or []
        out = observe(parse_arg(args[0]) if args else {})
        out["_id"] = req.get("_id")
        print(json.dumps(out, ensure_ascii=False), flush=True)


def main() -> None:
    arg = parse_arg(sys.argv[1]) if len(sys.argv) > 1 else {}
    print(json.dumps(observe(arg), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    if os.environ.get("MYWANT_MRS_SERVE") == "1":
        serve()
    else:
        main()
