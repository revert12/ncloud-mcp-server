"""Credential profiles.

Profiles are read from the Ncloud CLI file ``~/.ncloud/configure`` (INI format,
one section per profile). Environment variables ``NCLOUD_ACCESS_KEY`` /
``NCLOUD_SECRET_KEY`` / ``NCLOUD_ZONE`` add a profile named ``env-<zone>``.

Rules (a profile that breaks one is disabled and reported, never used):
  * ``ncloud_zone`` must be set explicitly: pub | gov | fin
  * the profile name must end with ``-<zone>`` (e.g. ``mycompany-pub``, ``customer-gov``),
    so the zone is visible wherever the name appears
  * name characters: lowercase letters, digits, hyphen
  * ``ncloud_access_key_id`` and ``ncloud_secret_access_key`` are required

Recognized keys per section:
    ncloud_access_key_id      (required)
    ncloud_secret_access_key  (required)
    ncloud_zone               (required)
    ncloud_api_url            (ignored; used by the Ncloud CLI)

Secrets never leave this module except to sign requests.
"""

from __future__ import annotations

import configparser
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

ZONES = ("pub", "gov", "fin")
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*-(pub|gov|fin)$")


@dataclass(frozen=True)
class Profile:
    name: str
    zone: str
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)

    def public_view(self) -> dict:
        # The first 4 characters only when the key is long enough that they reveal little.
        masked = self.access_key[:4] + "…" if len(self.access_key) >= 8 else "…"
        return {"name": self.name, "zone": self.zone, "access_key": masked}


@dataclass
class LoadResult:
    profiles: dict[str, Profile]
    problems: list[dict[str, str]]
    source: str | None  # the credentials file that was read, None when none was
    path: str | None = None  # where the credentials file is looked for (None: no home directory)
    warnings: list[dict[str, str]] = field(default_factory=list)


DEFAULT_PATH = "~/.ncloud/configure"


def _config_path() -> tuple[Path, bool]:
    """(path, overridden): NCP_MCP_CONFIG, else ~/.ncloud/configure.

    Raises RuntimeError when the home directory cannot be found (Path.home()).
    """
    override = os.environ.get("NCP_MCP_CONFIG")
    if override:
        return Path(override).expanduser(), True
    return Path.home() / ".ncloud" / "configure", False


def _zone_shown(zone: str) -> str:
    """A wrong zone value as it may be shown: short words verbatim, anything else by length.

    A secret pasted into the zone field must not come back in an error message.
    """
    if len(zone) <= 8 and zone.isascii() and zone.isalnum():
        return f"'{zone}'"
    return f"of {len(zone)} characters"


def _key_problem(label: str, value: str) -> str | None:
    """Characters that never occur in an NCP key and would break signing or authentication.

    Only the kind of character is reported, never the value.
    """
    if not value.isascii():
        kind = "a non-ASCII character"
    elif any(c in value for c in "\"'"):
        kind = "a quote"
    elif any(c.isspace() for c in value):
        kind = "whitespace"
    elif any(ord(c) < 32 or ord(c) == 127 for c in value):
        kind = "a control character"
    else:
        return None
    return f"{label} contains {kind} (check for a copy-and-paste error)"


def validate(name: str, zone: str, access_key: str, secret_key: str) -> str | None:
    """Return an error message, or None if the profile is usable."""
    if not access_key or not secret_key:
        return "ncloud_access_key_id and ncloud_secret_access_key are required"
    if not zone:
        return "ncloud_zone is required (pub | gov | fin)"
    if zone not in ZONES:
        return f"ncloud_zone {_zone_shown(zone)} is invalid (pub | gov | fin)"
    m = _NAME_RE.match(name)
    if not m:
        return (
            f"profile name must be lowercase letters/digits/hyphens ending with '-{zone}' "
            f"(e.g. 'mycompany-{zone}')"
        )
    if m.group(1) != zone:
        return f"profile name ends with '-{m.group(1)}' but ncloud_zone is '{zone}'"
    return (_key_problem("ncloud_access_key_id", access_key)
            or _key_problem("ncloud_secret_access_key", secret_key))


def _parse_error(exc: configparser.Error, text: str, name: str) -> str:
    """Where the file could not be parsed: line numbers and section, never the line itself."""
    lines = set()
    if isinstance(getattr(exc, "lineno", None), int):
        lines.add(exc.lineno)
    for err in getattr(exc, "errors", None) or ():
        if isinstance(err, tuple) and err and isinstance(err[0], int):
            lines.add(err[0])
    where = ""
    if lines:
        first = min(lines)
        section = getattr(exc, "section", None)
        if not isinstance(section, str):
            # The last section header above the first bad line.
            section = None
            for line in text.splitlines()[:first - 1]:
                m = re.match(r"\s*\[([^\]]*)\]", line)
                if m:
                    section = m.group(1)
        nums = ", ".join(str(n) for n in sorted(lines)[:10])
        where = f" at line {nums}" if len(lines) == 1 else f" at lines {nums}"
        if section is not None:
            where += f" (section [{section}])"
    return (f"cannot parse {name}: {type(exc).__name__}{where}; "
            "no profile from this file is used")


def load_profiles() -> LoadResult:
    profiles: dict[str, Profile] = {}
    problems: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    file_profiles: set[str] = set()
    source: str | None = None
    path_str: str | None = None

    # A file that cannot be read is reported like a broken profile: the server still starts
    # (profiles are loaded at import) and ncp_profiles shows why nothing was loaded.
    text = None
    path: Path | None = None
    try:
        path, overridden = _config_path()
        path_str = str(path)
    except RuntimeError:
        problems.append({"name": "*", "error": "cannot find the home directory to read "
                                               f"{DEFAULT_PATH}; set NCP_MCP_CONFIG to the file, "
                                               "or use NCLOUD_ACCESS_KEY/NCLOUD_SECRET_KEY/NCLOUD_ZONE"})
    if path is not None:
        try:
            if path.is_file():
                # utf-8-sig: Windows PowerShell 5.1 writes UTF-8 files with a byte order mark.
                text = path.read_text(encoding="utf-8-sig")
                source = str(path)
            elif path.is_dir():
                problems.append({"name": "*", "error": f"cannot read {path}: it is a directory, "
                                                       "not a file"})
            elif overridden:
                problems.append({"name": "*", "error": f"NCP_MCP_CONFIG names {path}, which does "
                                                       "not exist"})
        except UnicodeDecodeError:
            problems.append({"name": "*", "error": f"cannot read {path.name}: not UTF-8 text "
                                                   "(save the file as UTF-8)"})
        except OSError as exc:
            problems.append({"name": "*", "error": f"cannot read {path.name}: {type(exc).__name__}"})

    if text is not None and path is not None:
        parser = configparser.ConfigParser(default_section="__none__", interpolation=None)
        try:
            parser.read_string(text, source=path.name)
        except configparser.Error as exc:
            problems.append({"name": "*", "error": _parse_error(exc, text, path.name)})
            parser = configparser.ConfigParser(default_section="__none__")
        for name in parser.sections():
            file_profiles.add(name)
            sec = parser[name]
            ak = sec.get("ncloud_access_key_id", "").strip()
            sk = sec.get("ncloud_secret_access_key", "").strip()
            zone = sec.get("ncloud_zone", "").strip().lower()
            err = validate(name, zone, ak, sk)
            if err:
                problems.append({"name": name, "error": err})
            else:
                profiles[name] = Profile(name, zone, ak, sk)

    env_ak = os.environ.get("NCLOUD_ACCESS_KEY", "").strip()
    env_sk = os.environ.get("NCLOUD_SECRET_KEY", "").strip()
    if env_ak or env_sk:
        zone = os.environ.get("NCLOUD_ZONE", "").strip().lower()
        # The zone is part of the name only when it is valid, so a wrong value is never echoed.
        name = f"env-{zone}" if zone in ZONES else "env"
        err = validate(name, zone, env_ak, env_sk)
        if err:
            err = (err.replace("ncloud_zone", "NCLOUD_ZONE")
                   .replace("ncloud_access_key_id", "NCLOUD_ACCESS_KEY")
                   .replace("ncloud_secret_access_key", "NCLOUD_SECRET_KEY"))
            problems.append({"name": name, "error": err})
        else:
            if name in file_profiles:
                warnings.append({"setting": "profile", "entry": name,
                                 "problem": f"profile '{name}' is in {path.name if path else 'the file'} "
                                            "and in the NCLOUD_* environment variables; the "
                                            "environment variables are used"})
                problems[:] = [p for p in problems if p["name"] != name]
            profiles[name] = Profile(name, zone, env_ak, env_sk)

    return LoadResult(profiles, problems, source, path_str, warnings)
