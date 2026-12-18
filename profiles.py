"""Several game installations, each its own profile, so their markets and versions never mix.

config.json keeps the list in "installs": [{"id", "game"}], and "active" names the one the window
shows. A profile's client facts (folder flavor such as _forever_, the client version from
.build.info) are read from its folder, never stored, so a game update is seen at once. Each profile
has its own sync state (what was shared, the community exchange) and its own addon backups; the
SavedVariables and the ForeverFlip_Shared addon live in the game folder itself.

Older configs had one "game": migrate() turns it into a one-element list whose profile keeps the
old state.json, so nothing already shared is sent again. "game" is still written for the active
install, so an older helper started on the same config finds a game.
"""

from __future__ import annotations

import functools
import ntpath  # game folders are Windows paths, also when the tests run on Linux
import pathlib
import re

import ffscan

FIRST = "main"  # the id of the first profile: it keeps the files of the single-install helper


def same_path(a, b) -> bool:
    return ntpath.normcase(ntpath.normpath(str(a))) == ntpath.normcase(ntpath.normpath(str(b)))


def migrate(config: dict) -> bool:
    """Brings `config` to the profile list; True when it changed (save it)."""
    before = (repr(config.get("installs") or []), config.get("active"), config.get("game"))
    installs = []
    for item in config.get("installs") or []:
        if isinstance(item, dict) and item.get("game") and item.get("id") \
                and not any(i["id"] == item["id"] or same_path(i["game"], item["game"]) for i in installs):
            installs.append({"id": str(item["id"]), "game": str(item["game"])})
    if not installs and config.get("game"):
        installs.append({"id": FIRST, "game": str(config["game"])})
    config["installs"] = installs
    ids = [i["id"] for i in installs]
    if config.get("active") not in ids:
        config["active"] = ids[0] if ids else None
    active = active_install(config)
    if active:
        config["game"] = active["game"]
    return before != (repr(config.get("installs")), config.get("active"), config.get("game"))


def active_install(config: dict) -> dict | None:
    return next((i for i in config.get("installs") or [] if i["id"] == config.get("active")), None)


def find_install(config: dict, game) -> dict | None:
    return next((i for i in config.get("installs") or [] if same_path(i["game"], game)), None)


def new_id(config: dict, game) -> str:
    used = {i["id"] for i in config.get("installs") or []}
    if not used:
        return FIRST
    path = pathlib.Path(str(game))
    base = re.sub(r"[^a-z0-9]+", "-", f"{path.parent.name}-{path.name}".lower()).strip("-") or "game"
    ident, n = base, 2
    while ident in used:
        ident, n = f"{base}-{n}", n + 1
    return ident


def add_install(config: dict, game, activate: bool = True) -> dict:
    """The profile of `game` (added when new); made active when `activate`."""
    migrate(config)
    install = find_install(config, game)
    if install is None:
        install = {"id": new_id(config, game), "game": str(game)}
        config["installs"].append(install)
    if activate:
        set_active(config, install["id"])
    return install


def remove_install(config: dict, ident: str) -> bool:
    """Forgets a profile (its game folder and files stay). The last one cannot be removed."""
    installs = config.get("installs") or []
    if len(installs) <= 1 or not any(i["id"] == ident for i in installs):
        return False
    config["installs"] = [i for i in installs if i["id"] != ident]
    if config.get("active") == ident:
        config["active"] = config["installs"][0]["id"]
    migrate(config)
    return True


def set_active(config: dict, ident: str) -> dict:
    install = next(i for i in config.get("installs") or [] if i["id"] == ident)
    config["active"] = ident
    config["game"] = install["game"]
    return install


def profile_folder(folder: pathlib.Path, install: dict | None) -> pathlib.Path:
    """Where a profile keeps its files: the helper's folder for the first one (as before)."""
    folder = pathlib.Path(folder)
    if not install or install["id"] == FIRST:
        return folder
    return folder / "profiles" / install["id"]


def state_path(folder: pathlib.Path, install: dict | None) -> pathlib.Path:
    path = profile_folder(folder, install) / "state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def backups_folder(folder: pathlib.Path, install: dict | None) -> pathlib.Path:
    return profile_folder(folder, install) / "addon-backups"


def client_info(game) -> dict:
    """{flavor, version, product, region} of a client folder; each None when unknown. The region is
    the Battle.net branch the client was installed for ("eu", "us", ...)."""
    game = pathlib.Path(str(game))
    info = {"flavor": game.name, "version": None, "product": None, "region": None}
    # an installation's .build.info lists every client in it: take the row of this folder's client
    wanted = {"_forever_": "wowf", "_retail_": "wow"}.get(game.name.lower())
    for path in (game / ".build.info", game.parent / ".build.info"):
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except OSError:
            continue
        if not lines:
            continue
        fields = [f.split("!")[0] for f in lines[0].split("|")]
        rows = [line.split("|") for line in lines[1:] if line.strip()]
        try:
            pi = fields.index("Product")
        except ValueError:
            continue
        vi = fields.index("Version") if "Version" in fields else None
        ai = fields.index("Active") if "Active" in fields else None
        bi = fields.index("Branch") if "Branch" in fields else None
        for row in rows:
            if len(row) <= pi or (ai is not None and (len(row) <= ai or row[ai] != "1")):
                continue
            if (row[pi] == wanted) if wanted else (row[pi] == "wowf" or len(rows) == 1):
                info["product"] = row[pi]
                if vi is not None and len(row) > vi:
                    info["version"] = row[vi] or None
                if bi is not None and len(row) > bi:
                    info["region"] = row[bi].strip().lower() or None
                return info
    return info


def describe(install: dict) -> str:
    """One line for the list: the folder, then the flavor and client version when known."""
    info = client_info(install["game"])
    extra = ", ".join(x for x in (info["flavor"], info["version"]) if x)
    return f'{install["game"]} ({extra})' if extra else install["game"]


def _roster(account: pathlib.Path) -> frozenset[tuple[str, str]] | None:
    """Forever writes <number>/<given name>-<surname>. Neither number nor surname is a ruleset."""
    names = set()
    found = False
    for realm in account.iterdir():
        if not realm.is_dir() or realm.name == "SavedVariables":
            continue
        region_mode = "" if realm.name.isdecimal() else realm.name.removesuffix(" (HC)")
        if region_mode and not ffscan.site_scope(region_mode + "-Alliance"):
            continue
        found = True
        for character in realm.iterdir():
            if character.is_dir() and character.name != "SavedVariables":
                names.add((region_mode, character.name.partition("-")[0].casefold()))
    # Also support a restored account with just its SavedVariables directory.
    return frozenset(names) if found else None


def roster_fingerprint(account: pathlib.Path) -> int | None:
    """Local, process-only change detector for the same directories that select prices."""
    try:
        return hash(_roster(account))
    except OSError:
        return None  # Retry when the directory becomes readable. The save itself did not change.


def _scope_realm(scope) -> str | None:
    if ffscan.site_scope(scope):
        return scope.rsplit("-", 1)[0].removesuffix(" (HC)")
    return None


def _character_scopes(char: dict, realm: str) -> set[str]:
    # An owner key omits the Hardcore marker. A homeScope saved on login knows both
    # that marker and the faction, even if the player last visited a neutral house.
    home = char.get("homeScope")
    snapshots = char.get("ownedSnapshots")
    seen = set(snapshots) if isinstance(snapshots, dict) else set()
    for field in ("journal", "listings"):
        rows = char.get(field)
        if isinstance(rows, (dict, list)):
            for row in rows.values() if isinstance(rows, dict) else rows:
                if isinstance(row, dict) and isinstance(row.get("scope"), str):
                    seen.add(row["scope"])
    if _scope_realm(home) == realm and not home.endswith("-Neutral"):
        neutral = home.rsplit("-", 1)[0] + "-Neutral"
        return {home, neutral} if neutral in seen else {home}
    return {s for s in seen if _scope_realm(s) == realm}


def _legacy_markets(path: pathlib.Path, text: str) -> set[str]:
    """Only direct keys of markets, never referenced houses in plans, imports or other tables."""
    if len(text) <= 2_000_000:
        return set(ffscan.saved_section(text, "markets"))
    # WoW writes one field per line. Count table boundaries instead of building
    # millions of history objects when an older save has no character information.
    markets = set()
    with path.open(encoding="utf-8-sig", errors="replace") as source:
        for line in source:
            if line == '["markets"] = {\n':
                break
        depth = 0
        for line in source:
            if line.startswith("}"):
                if depth == 0:
                    return markets
                depth -= 1
            elif line.endswith("{\n"):
                if depth == 0:
                    key = re.fullmatch(r'\["([^"]+)"\] = \{\n', line)
                    if key:
                        markets.add(key[1])
                depth += 1
    return set()


@functools.lru_cache(maxsize=32)
def _account_scopes(path: pathlib.Path, stamp: tuple[int, int], names: frozenset | None) -> frozenset[str]:
    """Cache only the selected markets. Leave the large price tables out of the Lua parser."""
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as source:
        text = source.read()
    chars = ffscan.saved_section(text, "chars")
    scopes, unknown = set(), set()
    for owner, char in chars.items():
        if not isinstance(owner, str) or not isinstance(char, dict):
            continue
        realm, _, name = owner.partition("-")
        # The addon names a Forever character "Lasqa Twinpeaks", the game's folder "Lasqa-Twinpeaks";
        # the roster keeps the given name, so the surname has to go here too, or no character matched.
        realm, name = realm.removesuffix(" (HC)"), name.partition(" ")[0].casefold()
        if not name or (names is not None and ("", name) not in names and (realm, name) not in names):
            continue
        used = _character_scopes(char, realm)
        scopes.update(used)
        if not used:
            unknown.add(realm)
    if unknown or not chars:
        # Older versions recorded only market keys. Never extend a known character's
        # selection with markets imported by a site pack or another player.
        realms = {realm for realm, _ in names or ()}
        for scope in _legacy_markets(path, text):
            realm = _scope_realm(scope)
            if realm and (realm in unknown or not chars and (names is None or "" in realms or realm in realms)):
                scopes.add(scope)
    return frozenset(scopes)


def forever_characters(game: pathlib.Path) -> bool:
    """Whether the game has made a character folder (WTF/Account/<account>/<number>/<name>) in any
    account: a character played here, even when the addon's save names none of them."""
    for account in pathlib.Path(game).glob("WTF/Account/*"):
        try:
            names = _roster(account) if account.is_dir() else None
        except OSError:
            continue
        if names:
            return True
    return False


def _region(game: pathlib.Path) -> str | None:
    """The client's region (EU, US, KR, TW): the Battle.net branch, else the portal in Config.wtf."""
    region = (client_info(game).get("region") or "").upper()
    if region in ("EU", "US", "KR", "TW"):
        return region
    try:
        text = (pathlib.Path(game) / "WTF" / "Config.wtf").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    found = re.search(r'^SET portal "(EU|US|KR|TW)"', text, re.M | re.I)
    return found[1].upper() if found else None


OFFICIAL_PACK = pathlib.Path("Interface/AddOns/ForeverFlip_Official/Data.lua")


def _pack_scopes(game: pathlib.Path) -> set[str]:
    """The houses of the site price pack installed for this game (its `covered` table)."""
    try:
        with (pathlib.Path(game) / OFFICIAL_PACK).open(encoding="utf-8", errors="replace") as source:
            head = source.read(20_000)
    except OSError:
        return set()
    block = re.search(r"local covered = \{(.*?)\n\}", head, re.S)
    found = re.findall(r'\["([^"]+)"\] = \d+', block[1]) if block else []
    return {scope for scope in found if ffscan.site_scope(scope) == scope}


def fallback_scopes(game: pathlib.Path, remembered=()) -> set[str]:
    """Houses for site prices when the addon's save names no character's house (a save written
    empty, or the addon not yet run with /reload), while the game's character folders show that
    someone plays here. A folder gives only a number and a name, not the ruleset or the faction, so:
    the houses Sync last found for this game, else those of the installed site price pack, else the
    three houses of the region's Normal realm."""
    if not forever_characters(game):
        return set()
    for found in (set(remembered), _pack_scopes(game)):
        found = {scope for scope in found if ffscan.site_scope(scope) == scope}
        if found:
            return found
    region = _region(game)
    return {f"{region} Normal-{side}" for side in ("Alliance", "Horde", "Neutral")} if region else set()


def forever_scopes(game: pathlib.Path) -> set[str]:
    """Discover the player's WoW Forever auction houses across accounts of this installation.

    Only the addon's local saves are read. Account IDs, character names and the numeric
    directory IDs never form part of the market keys returned to Sync.
    """
    game = pathlib.Path(game)
    if game.name.startswith("_") and game.name.endswith("_") and game.name.lower() != "_forever_":
        return set()
    scopes = set()
    for path in ffscan.saved_files(game):
        try:
            stamp = path.stat()
            scopes.update(_account_scopes(path, (stamp.st_mtime_ns, stamp.st_size), _roster(path.parent.parent)))
        except (OSError, ValueError, RecursionError, OverflowError):
            continue  # WoW can be replacing one account's file. Keep the others independent.
    return scopes
