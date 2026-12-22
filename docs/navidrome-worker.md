# Optional Navidrome worker

The [shared music folder](navidrome.md#connect-the-library) is enough for
Navidrome to import music and smart playlists. Add one `yubal-navidrome`
worker per yubal-sec instance if you want to scan after a batch of downloads or
check imported playlists. The worker needs HTTP access to both services
and two credential files. It never mounts the music folder.

If you already trigger a scan from a download hook or external service,
disable that trigger when switching to the worker. A file watcher may also
start scans while yubal-sec is still writing. Keep a way to scan changes made
outside yubal-sec, such as **Rescan** on the **Downloads** page.

## Prepare the servers

1. Make yubal-sec's data directory the root of a Navidrome library. A read-only
   mount in Navidrome is fine. Keep audio and playlists in their original
   relative locations. Enable playlist import and include the directory
   configured by `YUBAL_PLAYLISTS_DIR` (default `_Playlists`) in any playlist
   path filter.
2. Keep yubal-sec authentication enabled. Generate one **distinct import key**
   with at least 32 characters, for example with `openssl rand -base64 32`.
   Store it alone in a file outside the source tree. Give both the worker and
   the yubal-sec server access. Never reuse a regular API key or bot key.
3. Use a Navidrome release with [player API keys, form POST and targeted
   scans](https://www.navidrome.org/docs/developers/subsonic-api/) such as
   0.65.0. In **Players & API keys**, create a dedicated administrator player
   key. Only the worker should be able to read this file. Navidrome requires
   administrator rights for `startScan`. The worker posts this key in form data.
   Keep request bodies and authorization headers out of proxy logs. Use HTTPS
   outside a trusted local network.
4. For playlist verification, turn on **Report Real Path** for this player
   and set `NAVIDROME_MUSIC_ROOT` to the absolute library path **as Navidrome
   sees it**, for example `/music`. For scans alone, omit this setting and
   leave the player's path reporting at its default.
5. To offer **Open in Navidrome** after verification, set
   `NAVIDROME_PUBLIC_URL` to the HTTPS base URL users can open in a browser.
   Include any reverse proxy base path and omit `/app`. Users still need
   access to the playlist in Navidrome.

## Compose

Use the [optional overlay](../compose.navidrome.yaml) with the normal
[Compose file](../compose.yaml). In addition to yubal-sec's normal login settings,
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
read access to both files. Grant yubal-sec's `PUID` read access only to the import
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

On the yubal-sec API server, set `YUBAL_LIBRARY_IMPORT_ENABLED=true` and point
`YUBAL_IMPORT_KEY_FILE` to the import key. Run `yubal-navidrome` from the
installed `yubal-api` package as a separate user. Set `YUBAL_IMPORT_KEY_FILE`,
`NAVIDROME_API_KEY_FILE` and `NAVIDROME_URL` in the worker's environment.
It reads the keys once at startup and ignores yubal-sec's `.env`. Restart each
affected service after rotating its keys.

| Worker environment | Nix option under `services.yubal.navidrome` | Purpose |
| --- | --- | --- |
| `YUBAL_URL` | `yubalUrl` | Include any base path. Defaults to local port 8000, the Compose service, or the configured NixOS port. |
| `NAVIDROME_URL` | `url` | Required server base URL, including any base path, without `/rest`. |
| `NAVIDROME_LIBRARY_ID` | `libraryId` | Required when `getMusicFolders` returns several libraries. Use the actual numeric ID. |
| `NAVIDROME_SETTLE_SECONDS` | `settleSeconds` | Wait for a quiet queue, default 30 seconds. |
| `NAVIDROME_SCAN_TIMEOUT_SECONDS` | `scanTimeoutSeconds` | Time limit per requested scan, default 600 seconds. |
| `NAVIDROME_MUSIC_ROOT` | `musicRoot` | Optional absolute POSIX path for verification. |
| `NAVIDROME_PUBLIC_URL` | `publicUrl` | Optional browser base URL for verified playlist links. |

## Check the first import

1. In **Downloads**, look for **Navidrome** and **Rescan** in **Indexed
   library**. These appear when yubal-sec accepts scan requests, even if the
   worker is offline. **Rescan** queues an incremental scan of the selected
   Navidrome library. It does not rebuild yubal-sec's local index.
2. Sync a new playlist with a unique title. For an order check, include
   the same track twice. Once the queue is idle, allow the settling period
   and scan to finish. Check the job card for **Library scanned** or the
   number of tracks verified. A manual rescan alone has no job to verify.
3. Sync the same playlist again. If no files changed, yubal-sec skips the scan.
   A new cover, lyrics file or playlist rule can trigger a scan even when
   the audio is unchanged.

## What the status means

yubal-sec keeps pending changes across restarts. The worker checks them on
startup, on job events and every minute when idle. New writes restart the
settling period. The worker waits for any running scan before requesting a
quick scan of the changed directories. It handles up to 50 pending changes
per batch. If a batch covers more than 100 directories or lacks directory
information, as can happen after an interrupted write, the worker requests
an incremental scan of the selected library. It never requests a full scan.

**Scan complete** means the scanner finished without reporting an error.
Verification applies to individual jobs that exported a nonempty M3U. The
worker looks for exactly one visible playlist with the exported title,
then compares the count and real file paths in order, including duplicates.
If the job stays at **Library scanned**, check the player's access, title
uniqueness, **Report Real Path** and `NAVIDROME_MUSIC_ROOT`. Jobs that kept
a previous M3U skip verification. The worker never changes playlists or
their visibility.

**Scan failed** leaves the changes pending. Check connectivity, permissions,
library ID and the scan timeout. The worker retries transient failures with
backoff up to five minutes. For [authentication errors 40 and 44](https://www.navidrome.org/docs/developers/subsonic-api/#failed-logins)
it pauses until restarted. Check the player key and restart the worker.
If authentication fails only during playlist verification, the completed
job stays at **Library scanned**. A restart during a scan can cause another
quick scan. Scan retries never download the music again.
