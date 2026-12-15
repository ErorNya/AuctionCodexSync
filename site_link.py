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
- when the account opts in, sends active buyouts to the private listing endpoint.

Characters are sent as a number made from the character's name and a secret that never leaves this
computer: the site can tell one character from another but not who they are.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import hmac
import http.client
import json
import os
import pathlib
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

import acxscan
import github_login

SITE = "https://aucodex.duckdns.org"
TOKEN_FILE = "site-token.bin"
SECRET_FILE = "site-secret.txt"
PACKS = "site-packs"
UPLOAD = 2000  # journal entries a request; the site takes up to 5000
JOURNAL_VERSION = 2  # Re-read the saved journal once to recover previously collapsed same-second fills.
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


# Signing in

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
        if cancelled():
            if answer.get("access_token"):
                _revoke(site, answer["access_token"], agent)
            raise LinkError("signing in was cancelled")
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


def _revoke(site: str, token: str, agent: str) -> bool:
    try:
        _call(site, "/api/sync/logout", {}, token=token, agent=agent, timeout=15)
        return True
    except SignedOut:
        return True
    except (LinkError, http.client.HTTPException, urllib.error.URLError, OSError, ValueError):
        return False


def forget_site(folder: pathlib.Path, game: pathlib.Path | None, config: dict | None = None) -> None:
    """The token belongs to the whole app. Clear its plans in every known installation."""
    failures = []
    try:
        github_login.forget(folder, TOKEN_FILE)
    except OSError as exc:
        failures.append(f"Could not remove the local token: {exc}")
    games = {pathlib.Path(p["game"]) for p in (config or {}).get("installs") or [] if p.get("game")}
    if game:
        games.add(game)
    for install in games:
        path = install / "Interface/AddOns/AuctionCodex_Shared/Plans.lua"
        try:
            if path.is_file():
                _write(path, plans_file([], int(time.time())))
        except OSError as exc:
            failures.append(f"Could not clear plans: {exc}")
    if failures:
        raise OSError(" ".join(failures))


def sign_out(folder: pathlib.Path, game: pathlib.Path | None, site: str, agent: str = "AuctionCodexSync",
             config: dict | None = None) -> bool:
    """Sign out locally even when offline. Report whether the server session ended too."""
    token = load_token(folder)
    try:
        forget_site(folder, game, config)
    except OSError as exc:
        if token and not _revoke(site, token, agent):
            raise OSError(f"{exc}. Revoke the device on the site when back online.") from exc
        raise
    return not token or _revoke(site, token, agent)


# Houses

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


# Prices and plans into the game

def merge_packs(texts: list[str]) -> str:
    """Keep the freshest scan, coverage and hourly sales together per house.
    Faction packs overlap at neutral, and Sync may have one of them cached."""
    if len(texts) == 1:
        return texts[0]
    head, middle, tail = [], [], []
    covered, sales, kept = {}, {}, {}
    for n, text in enumerate(texts):
        part = "head"
        times = {}
        for line in text.splitlines():
            if part == "head":
                if n == 0:
                    head.append(line)
                if line == "local covered = {":
                    part = "covered"
            elif part in ("covered", "sales"):
                if line == "}":
                    part = "middle" if part == "covered" else "tail"
                    if n == 0:
                        (middle if part == "middle" else tail).append(line)
                    continue
                entry = re.match(r'\s*\["([^"]+)"\] = ', line)
                if not entry:
                    continue
                scope = entry[1]
                if part == "covered":
                    at = times[scope] = int(line[entry.end():].rstrip(","))
                    if scope not in covered or at > covered[scope][0]:
                        covered[scope] = at, line
                        sales.pop(scope, None)
                        kept.pop(scope, None)
                elif scope in times and times[scope] == covered[scope][0]:
                    sales[scope] = line
            elif part == "middle":
                if n == 0:
                    middle.append(line)
                if line == "shared.sales = {":
                    part = "sales"
            elif line.startswith("kept[#kept + 1] = "):
                part = "kept"
                scan = re.match(r'kept\[#kept \+ 1\] = "FF\d+\|([^|]+)\|', line)
                if scan and scan[1] in times:
                    if times[scan[1]] == covered[scan[1]][0]:
                        kept[scan[1]] = line
                else:
                    kept[line] = line
            elif part == "tail" and n == 0:
                tail.append(line)
    if covered:
        newest = max(at for at, _ in covered.values())
        head = [f"shared.generated = shared.generated or {newest}" if line.startswith("shared.generated = ")
                else line for line in head]
    return "\n".join([*head, *(line for _, line in covered.values()), *middle, *sales.values(),
                      *tail, *kept.values(), "shared.scans = kept", ""])


def _lua(value) -> str:
    if isinstance(value, str):
        return acxscan.lua_string(value)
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
        _write(folder / "AuctionCodex_Shared.toc", acxscan.SHARED_TOC)
    if not (folder / "Data.lua").exists():
        _write(folder / "Data.lua", "")
    _write(folder / "Plans.lua", plans_file(plans, generated))


def write_official(game: pathlib.Path, texts: list[str]) -> None:
    folder = game / "Interface" / "AddOns" / "AuctionCodex_Official"
    _write(folder / "AuctionCodex_Official.toc", OFFICIAL_TOC)
    _write(folder / "Data.lua", merge_packs(texts))


# The journal back to the site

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
    reader = acxscan._Reader(text)
    reader.i = text.find("{", at)
    chars = reader.value()
    return chars if isinstance(chars, dict) else {}


def journal_entries(chars: dict, key: bytes, sent: dict) -> tuple[list[dict], dict]:
    """Return upload rows and a per-character cursor. Only infer a missing house when unambiguous."""
    rows, newest = [], dict(sent)
    for owner, char in chars.items():
        journal = char.get("journal") if isinstance(char, dict) else None
        if not isinstance(journal, (list, dict)) or not isinstance(owner, str):
            continue
        entries = [e for e in (journal.values() if isinstance(journal, dict) else journal) if isinstance(e, dict)]
        houses = {site_scope(e["scope"]) if isinstance(e["scope"], str) else None
                  for e in entries if e.get("scope") is not None}
        house = next(iter(houses)) if len(houses) == 1 else None
        occurrences = Counter()
        who = char_id(key, owner)
        last = sent.get(owner, 0)
        for e in entries:
            at, kind, item = e.get("at"), e.get("kind"), item_of(e.get("key"))
            if not isinstance(at, (int, float)) or at < last or kind not in KINDS or item is None:
                continue
            raw = e.get("scope")
            scope = house if raw is None else site_scope(raw) if isinstance(raw, str) else None
            if not scope:
                continue
            row = {"char": who, "scope": scope, "at": int(at), "kind": kind, "item": item,
                   "units": int(e.get("qty") or 0), "amount": int(e.get("amount") or 0)}
            # The addon timestamps a batch of fills to the second. Number identical rows before
            # splitting requests so repeating a batch or the newest second keeps the same identities.
            identity = (scope, row["at"], kind, item, row["units"], row["amount"])
            occurrences[identity] += 1
            row["occurrence"] = occurrences[identity]
            if isinstance(e.get("plan"), (int, float)):
                row["plan"] = int(e["plan"])
            rows.append(row)
            newest[owner] = max(newest.get(owner, 0), int(at))
    return rows, newest


def listing_snapshots(chars, key, now):
    """Only numeric keys, auction IDs, amounts and timestamps cross this private link."""
    for owner, char in chars.items():
        snapshots = char.get("ownedSnapshots") if isinstance(char, dict) else None
        if not isinstance(owner, str) or not isinstance(snapshots, dict):
            continue
        for raw_scope, snap in snapshots.items():
            scope = site_scope(raw_scope) if isinstance(raw_scope, str) else None
            if not scope or not isinstance(snap, dict) or not isinstance(snap.get("rows"), (dict, list)):
                continue
            at, rev = snap.get("at"), snap.get("revision")
            if (type(at) is not int or type(rev) is not int or not 0 < rev < 2 ** 52
                    or not now - 48 * 3600 < at <= now + 300):
                continue
            rows, complete = [], snap.get("complete") is True
            stored = snap["rows"]
            if isinstance(stored, list) and stored:
                continue
            for ident, row in (stored or {}).items():
                if not isinstance(row, dict) or not re.fullmatch(r"[1-9][0-9]{0,17}", str(ident)):
                    complete = False
                    continue
                item = row.get("key")
                if not isinstance(item, str) or not re.fullmatch(r"(?:[ci]:[1-9]\d{0,8}|g:[1-9]\d{0,8}:#\d{1,9})", item, re.ASCII):
                    complete = False
                    continue
                if (not all(type(row.get(f)) is int and row[f] > 0 for f in ("price", "qty", "expires"))
                        or row["price"] >= 10 ** 13 or row["qty"] > 10 ** 7 or row["expires"] > at + 172800):
                    complete = False
                    continue
                if row["expires"] > now:
                    if len(rows) == 5000:
                        complete = False
                        break
                    rows.append({"auction": int(ident), "key": item, "price": row["price"],
                                 "qty": row["qty"], "expires": row["expires"]})
            packet = {"char": char_id(key, owner), "scope": scope, "at": at, "revision": rev,
                      "complete": complete, "rows": rows}
            removed = snap.get("removed")
            if not complete and isinstance(removed, dict):
                active = {row["auction"] for row in rows}
                closed = {int(ident) for ident, when in removed.items()
                          if type(when) is int and now - 172800 < when <= at
                          and re.fullmatch(r"[1-9][0-9]{0,17}", str(ident))}
                if closed - active:
                    packet["removed"] = sorted(closed - active, key=lambda n: (-removed.get(str(n), 0), n))[:5000]
            yield packet


# One pass

def exchange(game: pathlib.Path, folder: pathlib.Path, site: str, token: str, state: dict, scopes: set[str],
             saved_files: list[pathlib.Path], agent: str = "AuctionCodexSync") -> dict:
    """Prices and plans in, journal out. Returns what happened, for the window:
    {houses, official, plans, sent}. Raises SignedOut or LinkError."""
    link = state.setdefault("site", {})
    packs = pathlib.Path(folder) / PACKS
    houses = sorted({h for h in (house_of(s) for s in scopes) if h})
    texts, plans, fresh = [], [], False
    tracking, generation = False, 0
    identity = None
    written = []
    for region, house in houses:
        cached = packs / f"{region}-{house}.lua"
        since = int((link.get("packs") or {}).get(f"{region}-{house}") or 0) if cached.exists() else 0
        previous = cached.read_text(encoding="utf-8") if cached.exists() else None
        params = {"region": region, "house": house, "since": since}
        if previous is not None:
            params["digest"] = hashlib.sha256(previous.encode("utf-8")).hexdigest()
        query = urllib.parse.urlencode(params)
        feed = _call(site, "/api/sync/feed?" + query, token=token, agent=agent, timeout=120)
        # Older servers only include the username.
        account = feed.get("account") or feed.get("user")
        if identity is not None and account != identity:
            raise LinkError("The linked account changed while reading auction houses. Try again.")
        identity = account
        tracking = feed.get("track_listings") is True
        generation = feed.get("listing_generation", 0)
        if feed.get("official"):
            _write(cached, feed["official"])
            link.setdefault("packs", {})[f"{region}-{house}"] = int(feed.get("at") or 0)
            fresh = True
        text = feed.get("official") or previous
        if text:
            texts.append(text)
            # A correction can keep its timestamp. Retry a failed install from the cache.
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest() if feed.get("official") else params["digest"]
            written.append([f"{region}-{house}", digest])
        for plan in feed.get("plans") or []:
            plans.append({**plan, "scope": feed.get("scope")})
    # Use JSON-stable lists and include only the active houses. A missing addon needs
    # to be rebuilt from the cache even when the server has no newer snapshot.
    official = game / "Interface" / "AddOns" / "AuctionCodex_Official"
    if texts and (fresh or link.get("written") != written or not (official / "Data.lua").is_file()
                  or not (official / "AuctionCodex_Official.toc").is_file()):
        write_official(game, texts)
        link["written"] = written
    now = int(time.time())
    write_plans(game, plans, now)

    if not saved_files:
        # A download-only pass has no authority to alter the next private upload.
        link.update(ok_at=now, read_only=True)
        link.pop("error", None)
        return {"houses": len(houses), "official": fresh, "plans": len(plans), "sent": 0}
    key, sent_total = secret(folder), 0
    # Store only a local fingerprint. A new destination has never received these saves,
    # even when both accounts have the same listing consent generation.
    target = json.dumps([site.rstrip("/"), identity, token if not identity else None]).encode()
    fingerprint = hmac.new(key, target, hashlib.sha256).hexdigest()
    if link.get("destination") != fingerprint:
        for field in ("journal", "read", "listing_read"):
            link.pop(field, None)
        link["destination"] = fingerprint
    sent = link.setdefault("journal", {})
    if not tracking:
        link.pop("listing_read", None)
    for path in saved_files:
        try:
            stamp = path.stat()
            mark = [stamp.st_mtime_ns, stamp.st_size]
            checkpoint = link.get("read", {}).get(str(path))
            journal_done = checkpoint == [*mark, JOURNAL_VERSION]
            listing_mark = [*mark, generation]
            listings_due = tracking and link.get("listing_read", {}).get(str(path)) != listing_mark
            if journal_done and not listings_due:
                continue
            chars = read_chars(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, acxscan.LuaError):
            continue
        if not journal_done:
            upgrade = isinstance(checkpoint, list) and checkpoint[2:] != [JOURNAL_VERSION]
            rows, newest = journal_entries(chars, key, {} if upgrade else sent)
            for n in range(0, len(rows), UPLOAD):
                _call(site, "/api/sync/journal", {"entries": rows[n:n + UPLOAD]}, token=token, agent=agent, timeout=120)
            for owner, at in newest.items():
                sent[owner] = max(sent.get(owner, 0), at)
            sent_total += len(rows)
            link.setdefault("read", {})[str(path)] = [*mark, JOURNAL_VERSION]
        if listings_due:
            for snapshot in listing_snapshots(chars, key, now):
                ack = _call(site, "/api/sync/listings", snapshot, token=token, agent=agent, timeout=120)
                if ack.get("accepted") is not True:
                    raise LinkError("The site did not accept the listing snapshot.")
            link.setdefault("listing_read", {})[str(path)] = listing_mark
    link["ok_at"] = now
    link.pop("read_only", None)
    link.pop("error", None)
    return {"houses": len(houses), "official": fresh, "plans": len(plans), "sent": sent_total}
