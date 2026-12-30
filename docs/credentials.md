# Credentials

[한국어](credentials.ko.md) | **English** · [README](../README.md)

The server reads `~/.ncloud/configure` (INI), the same file the Ncloud CLI uses. Each section is one profile.

```ini
[mycompany-pub]
ncloud_access_key_id = <access key>
ncloud_secret_access_key = <secret key>
ncloud_zone = pub

[customer-a-gov]
ncloud_access_key_id = <gov access key>
ncloud_secret_access_key = <gov secret key>
ncloud_zone = gov
```

**Profile rules** (a profile that breaks one is not used; `ncp_profiles` lists it under `disabled` with the reason)
- `ncloud_zone` (`pub`, `gov` or `fin`) is required.
- Profile names use lowercase letters, digits and hyphens, and **must end with the zone** (`-pub`, `-gov`, `-fin`),
  so the zone is visible from the name alone. For the same reason `[DEFAULT]` cannot be used.
- With two or more profiles, every call must name its `profile`. There is no default profile.
- Usable profile names are written into the tool definitions as choices when the server starts.
  Restart the MCP server after changing profiles.
- `ncp_profiles(verify=true)` asks STS (`caller-identity`) which NCP account and user each key really belongs to, in every zone.

The Ncloud CLI can use the same profiles with `--profile <name>`.

- Setting the environment variables `NCLOUD_ACCESS_KEY`, `NCLOUD_SECRET_KEY` and `NCLOUD_ZONE` adds an `env-<zone>` profile.
  If the file has a profile of the same name, the environment variables win and `config_warnings` says so.
- `NCP_MCP_CONFIG` changes the location of the config file. `ncp_profiles` shows the file it read as `source`;
  a file named by `NCP_MCP_CONFIG` that is missing, a directory, or not valid INI (with the line number and
  section, never the line itself) is reported under `disabled`.
- A key with a non-ASCII character, whitespace, a quote or a control character disables its profile
  (usually a copy-and-paste error); the reason names the key, never its value.
