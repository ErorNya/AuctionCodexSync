"""The link between the Sync helper and the Auction Codex site (aucodex.duckdns.org).

Signing in works like GitHub's device flow: the helper asks the site for a code of eight letters,
the player types it on the site's Link page while signed in there, and the helper receives a token
of its own. The token is kept beside the GitHub one, encrypted with Windows DPAPI.

With the token, each pass of the helper:
- brings Blizzard's hourly prices of the player's auction houses into AuctionCodex_Official, so the
  game has them without downloading the price pack by hand;
- writes the player's plans from the site into AuctionCodex_Shared/Plans.lua, which the addon reads
  as AuctionCodexPlans;
- sends the addon's journal (buys, posts, sales) back, so the site's Desk can say what to do next.

Characters are sent as a number made from the character's name and a secret that never leaves this
computer: the site can tell one character from another but not who they are.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import pathlib
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

import ffscan
import github_login

SITE = "https://aucodex.duckdns.org"
TOKEN_FILE = "site-token.bin"
SECRET_FILE = "site-secret.txt"
PACKS = "site-packs"
UPLOAD = 2000  # journal entries a request; the site takes up to 5000
KINDS = ("buy", "sell", "post", "vendor", "expired", "cancel", "return")

# The site's house ids (site/export.py): ruleset -> Alliance, Horde, Neutral.
HOUSES = {
    "PvP": (110, 113, 116), "Normal": (111, 114, 117), "Hardcore": (112, 115, 118),
    "Roleplay": (119, 120, 121), "Roleplay PvP": (123, 124, 125),
}
SIDES = ("Alliance", "Horde", "Neutral")
SCOPE = re.compile(r"^(US|EU|KR|TW) (.+?)( \(HC\))?-(Alliance|Horde|Neutral)$")

OFFICIAL_TOC = """## Interface: 16001
## Title: Auction Codex Official Prices
## Notes: Auction prices from Blizzard Entertainment's Game Data API. Written by Auction Codex Sync from the site.
## Group: AuctionCodex
## OptionalDeps: AuctionCodex_Shared

Data.lua
"""


class LinkError(RuntimeError):
    pass


class SignedOut(LinkError):
    """The site no longer knows the token: signed out there, or it expired."""


def site_url(config: dict | None = None) -> str:
    given = os.environ.get("ACX_SITE") or (config or {}).get("site") or SITE
    return str(given).rstrip("/")


def _call(site: str, path: str, body=None, token: str | None = None, agent: str = "AuctionCodexSync",
          timeout: int = 60) -> dict:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(site + path, data=data, method="GET" if body is None else "POST")
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", agent)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401 and token:
            raise SignedOut("the site no longer knows this helper; sign in to the site again") from exc
        if exc.code == 429:
            raise LinkError("the site is busy; try again in a few minutes") from exc
        raise LinkError(f"the site answered {exc.code} {exc.reason}") from exc


# --- Signing in ------------------------------------------------------------------------------------

def start(site: str, agent: str = "AuctionCodexSync") -> dict:
    """{device_code, user_code, verification_uri, interval, expires_in}."""
    answer = _call(site, "/api/sync/start", {}, agent=agent)
    if "device_code" not in answer:
        raise LinkError("the site gave no code")
    answer.setdefault("interval", 5)
    answer.setdefault("expires_in", 900)
    answer.setdefault("verification_uri", site + "/#/link")
    return answer


def wait_for_token(site: str, device: dict, cancelled=lambda: False, sleep=time.sleep, clock=time.monotonic,
                   agent: str = "AuctionCodexSync") -> str:
    """Polls until the code is typed on the site (returns the token) or it expires."""
    interval = max(1, int(device.get("interval", 5)))
    deadline = clock() + int(device.get("expires_in", 900))
    while clock() < deadline:
        for _ in range(interval * 4):
            if cancelled():
                raise LinkError("signing in was cancelled")
            sleep(0.25)
        answer = _call(site, "/api/sync/token", {"device_code": device["device_code"]}, agent=agent)
        if answer.get("access_token"):
            return answer["access_token"]
        error = answer.get("error")
        if error == "authorization_pending":
            continue
        if error == "slow_down":
            interval += 5
            continue
        if error == "expired_token":
            break
        raise LinkError(error or "the site gave no token")
    raise LinkError("the code expired before it was entered; sign in again")


def save_token(folder: pathlib.Path, token: str) -> None:
    github_login.save_token(folder, token, TOKEN_FILE)


def load_token(folder: pathlib.Path) -> str | None:
    return github_login.load_token(folder, TOKEN_FILE)


def sign_out(folder: pathlib.Path, game: pathlib.Path | None, site: str, agent: str = "AuctionCodexSync") -> None:
    """Ends the token on the site (when it can be reached), forgets it here, and empties the plans."""
    token = load_token(folder)
    if token:
        try:
            _call(site, "/api/sync/logout", {}, token=token, agent=agent, timeout=15)
        except (LinkError, urllib.error.URLError, OSError, ValueError):
            pass
    github_login.forget(folder, TOKEN_FILE)
    if game:
        write_plans(game, [], int(time.time()))


# --- Houses ----------------------------------------------------------------------------------------

def site_scope(scope: str) -> str | None:
    """The site's name of an auction house: "EU Normal-Alliance"; a hardcore one is "EU Hardcore-…".
    None for a house the site does not collect (realms of other servers)."""
    m = SCOPE.match(scope or "")
    if not m:
        return None
    region, ruleset, hc, side = m.groups()
    if hc:
        ruleset = "Hardcore"
    if ruleset not in HOUSES:
        return None
    return f"{region} {ruleset}-{side}"


def house_of(scope: str) -> tuple[str, int] | None:
    name = site_scope(scope)
    if not name:
        return None
    region, rest = name.split(" ", 1)
    ruleset, side = rest.rsplit("-", 1)
    return region.lower(), HOUSES[ruleset][SIDES.index(side)]


# --- Prices and plans into the game ----------------------------------------------------------------

def merge_packs(texts: list[str]) -> str:
    """One Data.lua from the site's packs of several houses. Each pack is the collector's data_file():
    a header, the `covered` lines, the code that keeps the community scans, then one `kept[...]` line
    per scan. The neutral house comes in every pack of its rules: each line is taken once."""
    if len(texts) == 1:
        return texts[0]
    head, middle, covered, kept = [], [], [], []
    for n, text in enumerate(texts):
        part = "head"
        for line in text.splitlines():
            if part == "head":
                if n == 0:
                    head.append(line)
                if line == "local covered = {":
                    part = "covered"
            elif part == "covered":
                if line == "}":
                    part = "middle"
                    if n == 0:
                        middle.append(line)
                elif line not in covered:
                    covered.append(line)
            elif line.startswith("kept[#kept + 1] = "):
                part = "kept"
                if line not in kept:
                    kept.append(line)
            elif part == "middle":
                if n == 0:
                    middle.append(line)
    return "\n".join(head + covered + middle + kept + ["shared.scans = kept"]) + "\n"


def _lua(value) -> str:
    if isinstance(value, str):
        return ffscan.lua_string(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(int(value)) if float(value).is_integer() else repr(float(value))
    return "nil"


def plans_file(plans: list[dict], generated: int) -> str:
    lines = ["-- Written by Auction Codex Sync from your plans on the site. Replaced at every sync.",
             "AuctionCodexPlans = {", f"    generated = {int(generated)},", "    plans = {"]
    for plan in plans:
        lines.append("        {")
        for key in ("id", "title", "state", "scope"):
            lines.append(f"            {key} = {_lua(plan.get(key))},")
        lines.append("            items = {")
        for item in plan.get("items") or []:
            fields = ", ".join(f"{k} = {_lua(item.get(src))}" for k, src in (
                ("item", "item"), ("action", "action"), ("quantity", "quantity"), ("max", "max_price"),
                ("target", "target")) if item.get(src) is not None)
            lines.append(f"                {{ {fields} }},")
        lines += ["            },", "        },"]
    lines += ["    },", "}"]
    return "\n".join(lines) + "\n"


def _write(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def write_plans(game: pathlib.Path, plans: list[dict], generated: int) -> None:
    folder = game / "Interface" / "AddOns" / "AuctionCodex_Shared"
    if not (folder / "AuctionCodex_Shared.toc").exists():
        _write(folder / "AuctionCodex_Shared.toc", ffscan.SHARED_TOC)
    if not (folder / "Data.lua").exists():
        _write(folder / "Data.lua", "")
    _write(folder / "Plans.lua", plans_file(plans, generated))


def write_official(game: pathlib.Path, texts: list[str]) -> None:
    folder = game / "Interface" / "AddOns" / "AuctionCodex_Official"
    _write(folder / "AuctionCodex_Official.toc", OFFICIAL_TOC)
    _write(folder / "Data.lua", merge_packs(texts))


# --- The journal back to the site ------------------------------------------------------------------

def secret(folder: pathlib.Path) -> bytes:
    path = pathlib.Path(folder) / SECRET_FILE
    try:
        known = path.read_text(encoding="ascii").strip()
        if len(known) >= 32:
            return known.encode("ascii")
    except OSError:
        pass
    made = secrets.token_hex(32)
    _write(path, made)
    return made.encode("ascii")


def char_id(key: bytes, owner: str) -> int:
    """A stable number for a character, which says nothing about its name without this computer's secret."""
    return int(hmac.new(key, owner.encode("utf-8"), hashlib.sha256).hexdigest()[:13], 16)


def item_of(key) -> int | None:
    m = re.match(r"^[cig]:(\d+)", key) if isinstance(key, str) else None
    return int(m.group(1)) if m else None


def read_chars(text: str) -> dict:
    """AuctionCodexData.chars of a saved file, read alone: the rest (price history) is most of the file.
    The game writes the table's keys at the start of their lines."""
    start = text.find("AuctionCodexData")
    raw = text.find("\nAuctionCodexRaw")
    at = text.find('\n["chars"] = {', start)
    if start < 0 or at < 0 or (0 <= raw < at):
        return {}
    reader = ffscan._Reader(text)
    reader.i = text.find("{", at)
    chars = reader.value()
    return chars if isinstance(chars, dict) else {}


def journal_entries(chars: dict, key: bytes, sent: dict) -> tuple[list[dict], dict]:
    """The site's journal rows of entries not sent yet, and the newest time per character after them.
    An entry without its auction house takes the character's newest house from its buys."""
    rows, newest = [], dict(sent)
    for owner, char in chars.items():
        journal = char.get("journal") if isinstance(char, dict) else None
        if not isinstance(journal, (list, dict)) or not isinstance(owner, str):
            continue
        entries = [e for e in (journal.values() if isinstance(journal, dict) else journal) if isinstance(e, dict)]
        house = None
        for e in sorted(entries, key=lambda e: e.get("at") or 0):
            if isinstance(e.get("scope"), str) and site_scope(e["scope"]):
                house = site_scope(e["scope"])
        who = char_id(key, owner)
        last = sent.get(owner, 0)
        for e in entries:
            at, kind, item = e.get("at"), e.get("kind"), item_of(e.get("key"))
            if not isinstance(at, (int, float)) or at < last or kind not in KINDS or item is None:
                continue
            scope = site_scope(e["scope"]) if isinstance(e.get("scope"), str) else None
            scope = scope or house
            if not scope:
                continue
            row = {"char": who, "scope": scope, "at": int(at), "kind": kind, "item": item,
                   "units": int(e.get("qty") or 0), "amount": int(e.get("amount") or 0)}
            if isinstance(e.get("plan"), (int, float)):
                row["plan"] = int(e["plan"])
            rows.append(row)
            newest[owner] = max(newest.get(owner, 0), int(at))
    return rows, newest


# --- One pass ----------------------------------------------------------------------------------------

def exchange(game: pathlib.Path, folder: pathlib.Path, site: str, token: str, state: dict, scopes: set[str],
             saved_files: list[pathlib.Path], agent: str = "AuctionCodexSync") -> dict:
    """Prices and plans in, journal out. Returns what happened, for the window:
    {houses, official, plans, sent}. Raises SignedOut or LinkError."""
    link = state.setdefault("site", {})
    packs = pathlib.Path(folder) / PACKS
    houses = sorted({h for h in (house_of(s) for s in scopes) if h})
    texts, plans, fresh = [], [], False
    for region, house in houses:
        cached = packs / f"{region}-{house}.lua"
        since = int((link.get("packs") or {}).get(f"{region}-{house}") or 0) if cached.exists() else 0
        query = urllib.parse.urlencode({"region": region, "house": house, "since": since})
        feed = _call(site, "/api/sync/feed?" + query, token=token, agent=agent, timeout=120)
        if feed.get("official"):
            _write(cached, feed["official"])
            link.setdefault("packs", {})[f"{region}-{house}"] = int(feed.get("at") or 0)
            fresh = True
        if cached.exists():
            texts.append(cached.read_text(encoding="utf-8"))
        for plan in feed.get("plans") or []:
            plans.append({**plan, "scope": feed.get("scope")})
    if texts and (fresh or link.get("written") != sorted(link.get("packs", {}).items())):
        write_official(game, texts)
        link["written"] = sorted(link.get("packs", {}).items())
    now = int(time.time())
    write_plans(game, plans, now)

    key, sent_total = secret(folder), 0
    sent = link.setdefault("journal", {})
    for path in saved_files:
        try:
            stamp = path.stat()
            mark = [stamp.st_mtime_ns, stamp.st_size]
            if link.get("read", {}).get(str(path)) == mark:
                continue
            chars = read_chars(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ffscan.LuaError):
            continue
        rows, newest = journal_entries(chars, key, sent)
        for n in range(0, len(rows), UPLOAD):
            _call(site, "/api/sync/journal", {"entries": rows[n:n + UPLOAD]}, token=token, agent=agent, timeout=120)
        sent.update(newest)
        sent_total += len(rows)
        link.setdefault("read", {})[str(path)] = mark
    link["ok_at"] = now
    link.pop("error", None)
    return {"houses": len(houses), "official": fresh, "plans": len(plans), "sent": sent_total}
