# Optional Navidrome worker

If Navidrome's file watcher already meets your needs, keep using it. To request
one scan after a batch of downloads and check the imported playlists, run one
`yubal-navidrome` worker per Yubal instance. The worker only needs HTTP access
to the two services and two credential files.

## Prepare the servers

1. Make Yubal's data directory the root of a Navidrome library. A read-only
   mount in Navidrome is fine. Keep audio and playlists in their original
   relative locations. Enable playlist import and include the directory
   configured by `YUBAL_PLAYLISTS_DIR` (default `_Playlists`) in any playlist
   path filter.
2. Keep Yubal authentication enabled. Generate one **distinct import key**
   with at least 32 characters, for example with `openssl rand -base64 32`.
   Store it alone in a file outside the source tree. Give both the worker and
   the Yubal server access. Never reuse a regular API key or bot key.
3. Use a Navidrome release with [player API keys, form POST and targeted
   scans](https://www.navidrome.org/docs/developers/subsonic-api/) such as
   0.65.0. In **Players & API keys**, create a dedicated administrator player
   key. Only the worker should be able to read this file. Navidrome requires
   administrator rights for `startScan`. The worker posts this key in form data.
   Keep request bodies and authorization headers out of proxy logs. Use HTTPS
   outside a trusted local network.
4. For playlist verification, turn on **Report Real Path** for this player
   and set `NAVIDROME_MUSIC_ROOT` to the absolute library path **as Navidrome
   sees it**, for example `/music`. The worker compares strings and never
   opens that directory.

## Compose

Use the [optional overlay](../compose.navidrome.yaml) with the normal
[Compose file](../compose.yaml). In addition to Yubal's normal login settings,
set the following environment variables. The two file paths refer to files on
the host. Keep them outside both the build context and the music library.

```dotenv
YUBAL_IMPORT_KEY_FILE=/run/secrets/yubal-import-key
NAVIDROME_API_KEY_FILE=/run/secrets/navidrome-player-key
NAVIDROME_URL=https://music.example.org
NAVIDROME_MUSIC_ROOT=/music
NAVIDROME_PUBLIC_URL=https://music.example.org
```

Compose mounts file secrets with host permissions. Grant the worker UID/GID
(`NAVIDROME_WORKER_UID` and `NAVIDROME_WORKER_GID`, both default to 10001)
read access to both files. Grant Yubal's `PUID` read access only to the import
key. The worker shares the built image and runs its own command as a non-root
user with a read-only filesystem, no published ports and no data or config
mounts.

```sh
docker compose -f compose.yaml -f compose.navidrome.yaml up -d --build
```

## NixOS

The [module](../nix/navidrome.nix) creates a separate systemd service with
a dynamic user. Use secret files outside the Nix store. Systemd delivers
copies to each service through `LoadCredential`.

```nix
services.yubal = {
  enable = true;
  auth.passwordFile = "/run/secrets/yubal-password";
  navidrome = {
    enable = true;
    url = "http://127.0.0.1:4533";
    apiKeyFile = "/run/secrets/navidrome-player-key";
    yubalKeyFile = "/run/secrets/yubal-import-key";
    musicRoot = "/music";
    publicUrl = "https://music.example.org";
  };
};
```

## Standalone and optional settings

Set `YUBAL_LIBRARY_IMPORT_ENABLED=true` and `YUBAL_IMPORT_KEY_FILE` on the
Yubal API server. Run `yubal-navidrome` from the installed `yubal-api` package
as a separate user with just the variables above. Pass them in the process
environment. The worker does not read Yubal's `.env`. Restart each affected
service after rotating its keys.

| Worker environment | Nix option under `services.yubal.navidrome` | Purpose |
| --- | --- | --- |
| `YUBAL_URL` | `yubalUrl` | Include any base path. Defaults to local port 8000, the Compose service, or the configured NixOS port. |
| `NAVIDROME_URL` | `url` | Required server base URL, including any base path, without `/rest`. |
| `NAVIDROME_LIBRARY_ID` | `libraryId` | Required when `getMusicFolders` returns several libraries. Use the actual numeric ID. |
| `NAVIDROME_SETTLE_SECONDS` | `settleSeconds` | Wait for a quiet queue, default 30 seconds. |
| `NAVIDROME_SCAN_TIMEOUT_SECONDS` | `scanTimeoutSeconds` | Time limit per requested scan, default 600 seconds. |
| `NAVIDROME_MUSIC_ROOT` | `musicRoot` | Optional absolute POSIX path for verification. |
| `NAVIDROME_PUBLIC_URL` | `publicUrl` | Optional browser base URL for verified playlist links. |

## What the status means

Yubal keeps pending changes across restarts. The worker checks them on
startup, on job events and every minute when idle. New writes restart the
settling period. The worker waits for any running scan before requesting a
quick scan of the changed audio and playlist directories. If Yubal requests
an incremental scan, the target covers the selected library. The worker
never requests a full scan.

**Scanned** means the scanner finished without reporting an error. **Verified**
also requires exactly one playlist with the exported title, the expected
count, and matching real file paths in order, including duplicates. Renamed
playlists, ambiguous names, simulated paths and mismatches stay at **Scanned**.
The worker never changes playlists or their visibility.

**Failed** leaves the changes pending. Check connectivity, permissions,
library ID and the scan timeout. The worker retries transient failures with
backoff up to five minutes. For [authentication errors 40 and 44](https://www.navidrome.org/docs/developers/subsonic-api/#failed-logins)
it pauses until restarted. Check the player key and restart the worker.
If authentication fails only during playlist verification, the completed
scan stays **Scanned**. A restart during a scan can cause another quick scan.
Retries never download the music again.
