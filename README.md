<div align="center">

<img src="./docs/logo.svg" alt="" width="128" height="128">

<h1>yubal-sec</h1>

**A fork of yubal, the self-hosted YouTube Music downloader, optimized for Navidrome.**

[![Fork of guillevc/yubal](https://img.shields.io/badge/fork_of-guillevc%2Fyubal-8b7ec8?style=flat-square&logo=github)](https://github.com/guillevc/yubal) [![Nix flake](https://img.shields.io/badge/nix-flake-8b7ec8?style=flat-square&logo=nixos&logoColor=white)](#%EF%B8%8F-nix) [![License: MIT](https://img.shields.io/badge/license-MIT-8b7ec8?style=flat-square)](./LICENSE)

[Differences](#-differences-from-yubal) · [Quick start](#-quick-start) · [Navidrome](#navidrome) · [Authentication](#-authentication) · [Configuration](#%EF%B8%8F-configuration) · [Browser extension](#-browser-extension)

</div>

Paste a YouTube Music link to download tagged audio, or subscribe to a playlist to keep it in sync. yubal-sec adds a login, API keys and a NixOS module.

**We recommend [Navidrome](#navidrome)** for streaming your library. With Navidrome, yubal-sec can create smart playlists from your subscriptions, trigger scans after downloads and verify the imported track order. You can also use the audio files and M3U playlists with other players or run yubal-sec without a media server.

> [!NOTE]
> **This is a fork.** yubal was created by **Guillermo Alfonso Varela Chouciño** ([@guillevc](https://github.com/guillevc)), its original author: the project lives at [guillevc/yubal](https://github.com/guillevc/yubal). yubal-sec is maintained by [@hearot](https://github.com/hearot), follows it closely, and is not affiliated with it.

## 🔀 Differences from yubal

Both projects support scheduled sync, deduplication, M3U playlists, synced lyrics and ReplayGain. Here's how this fork builds on [yubal v0.11.0](https://github.com/guillevc/yubal/tree/v0.11.0).

| | yubal v0.11.0 | yubal-sec |
| --- | --- | --- |
| **Navidrome** | Navidrome imports files during its own scans | An optional [worker](docs/navidrome-worker.md) requests a scan after each batch of changes, checks imported playlists and can link to verified results |
| **Smart playlists** | Exports the source playlist as M3U | Can also generate Navidrome rules (`.nsp`) for **Never played**, **Favorites** and **Rediscover** per subscription |
| **Library** | Skips tracks already at the expected path | Also indexes tracks by source ID and format, and reports library counts and missing files |
| **Incomplete syncs** | Exports the available tracks | Keeps the previous M3U when available and lets you retry just the recoverable failures |
| **Metadata** | Track and album tags, covers and `.lrc` lyrics | Adds disc numbers, credits, YouTube IDs, artist portraits and optional word timing (`.yaml`) when available |
| **Access** | Anyone who can reach the port can use it | [Password and API keys](#-authentication), including separate restricted keys for the bot and scan worker |
| **Other websites** | Allows all origins by default | Only sites you allow can call the API with a key |
| **Install** | A published Docker image | [Docker Compose or a Nix flake with a NixOS module](#-quick-start) |
| **Compose defaults** | Port published on every network | Port on `127.0.0.1` only, capabilities dropped |
| **Browser extension** | Published on Firefox Add-ons | Published in the releases of this repository, signed by Mozilla for Firefox, with an optional API key ([Browser extension](#-browser-extension)) |
| **Clients** | Standard yubal API | `GET /api/sec` identifies the fork and lists supported [API features](#library-and-job-api) |
| **Versions** | `v0.11.0` | `v0.11.0-sec`, then `v0.11.0-sec.1` and so on for updates to the fork. Packages keep version `0.11.0`. |

- **Hardening** — the cookies file is written atomically and readable by its owner only, uploads are size-limited and checked to really be a cookies file, only real YouTube links are accepted, and no artist or album name (`..`, for instance) can make a file land outside the library
- **Sturdier downloads** — one odd track (no artist, no duration, a lyrics server answering garbage) no longer fails the whole job, an album with an unavailable track keeps its track numbers and year, and a download cancelled halfway leaves no untagged file behind
- **Bug fixes** — in the job queue (cancelling a job that is about to start, timeouts overlapping with the next job), the scheduler (it no longer stops after a failed run), live logs, and the cookies uploaded while it is running (`HttpOnly` ones included)

Music remains in standard audio and playlist formats. Back up the configuration directory before upgrading. The API migrates the subscription database on startup. With [`YUBAL_AUTH=off`](#without-a-login) it accepts the clients of yubal as they are. The [Telegram bot](https://github.com/hearot/yubal-telegram-bot) works with both.

Bugs of yubal itself are best reported to the [original project](https://github.com/guillevc/yubal/issues) — after checking that they are not due to what this fork changes, which its author knows nothing about.

## 📖 How It Works

Downloading music is easy. _Organizing_ it is the hard part.

yubal-sec organizes music from a YouTube Music URL into a tagged library.

```
data/
├── Pink Floyd/
│   └── 1973 - The Dark Side of the Moon/
│       ├── 01 - Speak to Me.opus
│       ├── 01 - Speak to Me.lrc
│       ├── 02 - Breathe.opus
│       ├── 02 - Breathe.lrc
│       └── cover.jpg
│
├── Radiohead/
│   └── 1997 - OK Computer/
│       ├── 01 - Airbag.opus
│       ├── 01 - Airbag.lrc
│       ├── 02 - Paranoid Android.opus
│       ├── 02 - Paranoid Android.lrc
│       └── cover.jpg
│
└── _Playlists/
    ├── My Favorites [n2g-XhDv].m3u
    └── My Favorites [n2g-XhDv].jpg
```

When downloading a playlist, each track lives in its album folder; the M3U file references it:

```m3u
#EXTM3U
#EXTINF:239,Pink Floyd - Breathe
../Pink Floyd/1973 - The Dark Side of the Moon/02 - Breathe.opus
#EXTINF:386,Radiohead - Paranoid Android
../Radiohead/1997 - OK Computer/02 - Paranoid Android.opus
```

## ✨ Features

- **Web UI** — Real-time progress, job queue, works on mobile
- **Albums, playlists & tracks** — Paste any YouTube Music link, get organized files
- **Scheduled sync** — Subscribe to playlists; new tracks appear in your library automatically
- **Smart deduplication** — Same track across 10 playlists? Stored once, referenced everywhere
- **Reliable downloads** — Automatic retry on failures, graceful cancellation
- **Automatic lyrics** — Synced `.lrc` files and optional [word timing](docs/navidrome.md#choose-optional-features) in `.yaml` when available
- **ReplayGain tagging** — Track gain for consistent volume and album gain for complete albums
- **Format options** — `opus` (best quality/size), mp3, or m4a — direct download when available, transcoded otherwise
- **[Navidrome integration](#navidrome)** — Smart playlists, automatic scans and verified playlist links. See [other media servers](#-media-server-integration) for file compatibility.
- **[CLI](packages/yubal/src/yubal/cli/README.md)** — Download and inspect metadata from the terminal

## 🧩 Browser Extension

Download tracks and subscribe to playlists directly from YouTube and YouTube Music without leaving the page.

The extension of yubal-sec is not in any store: it is published in the [releases of this repository](https://github.com/hearot/yubal-sec/releases?q=Extension), those named "Extension".

- **Firefox** — open [`yubal-sec-extension-0.1.0-firefox.xpi`](https://github.com/hearot/yubal-sec/releases/download/ext-v0.1.0/yubal-sec-extension-0.1.0-firefox.xpi) with Firefox and accept the installation. The file is signed by Mozilla for self-distribution, so it stays installed. Firefox does not update it: a new version is a new file from a later release.
- **Chrome, Edge, Brave** — download and extract [`yubal-sec-extension-0.1.0-chrome.zip`](https://github.com/hearot/yubal-sec/releases/download/ext-v0.1.0/yubal-sec-extension-0.1.0-chrome.zip). Open `chrome://extensions` or `edge://extensions`, turn on **Developer mode**, click **Load unpacked** and pick the extracted folder.

Then open the extension, set the URL of your server and, if it has a login, an [API key](#api-keys) created for it. More in the extension's [README.md](extension/README.md), which also says how to [build it from source](extension/README.md#build-from-source).

## 🚀 Quick Start

yubal-sec runs with [Docker Compose](#-docker-compose) or with [Nix](#%EF%B8%8F-nix). If you already have a library, follow the [upgrade guide](docs/navidrome.md#upgrade-an-existing-library) before starting the new version.

> [!IMPORTANT]
> **Set a password first.** This fork asks for a login, and until a password is set it lets nobody in: the web interface tells you what is missing. See [Authentication](#-authentication) for API keys, and for how to turn the login off.

### 🐳 Docker Compose

The [compose.yaml](compose.yaml) in this repository builds yubal-sec from your checkout.

```bash
git clone https://github.com/hearot/yubal-sec.git
cd yubal-sec
echo "YUBAL_AUTH_PASSWORD=$(openssl rand -base64 18)" >> .env   # or one of your choice
docker compose up -d --build
# Open http://localhost:8000 and log in with the password in .env
```

It is configured with environment variables, set in the shell or in an `.env` file next to `compose.yaml`:

| Variable               | Description                                            | Default     |
| ---------------------- | ------------------------------------------------------ | ----------- |
| `YUBAL_AUTH_PASSWORD`  | Password of the web interface                          | —           |
| `YUBAL_AUTH`           | `off` to run [without a login](#without-a-login)       | `on`        |
| `YUBAL_API_KEY`        | API key for programs, set by you (32+ characters)      | —           |
| `PUID` / `PGID`        | User and group that own the downloaded files           | `1000`      |
| `YUBAL_BIND`           | Address of the host the port is published on           | `127.0.0.1` |
| `YUBAL_PORT`           | Port of the host                                       | `8000`      |
| `YUBAL_DATA_DIR`       | Directory of the host for the music library            | `./data`    |
| `YUBAL_CONFIG_DIR`     | Directory of the host for the settings and the cookies | `./config`  |
| `YUBAL_TZ`             | Timezone (IANA format)                                 | `UTC`       |
| `YUBAL_SCHEDULER_CRON` | Cron schedule for auto-sync                            | `0 0 * * *` |

To reach yubal from other devices of your network, set `YUBAL_BIND=0.0.0.0`. Any other [option](#%EF%B8%8F-configuration) goes in the `environment` of the service.

> [!TIP]
> **Volume permissions:** Set `PUID`/`PGID` to match your host user (run `id` to check). This also ensures compatibility with podman rootless. If `/app/data` is an NFS/Unraid mount that does not allow `chown`, make sure it is already writable by the configured `PUID`/`PGID`.

<details>
<summary>Using the image of the original project instead</summary>

The original project publishes `ghcr.io/guillevc/yubal`. It does not include the changes of this fork.

```yaml
# compose.yaml
services:
  yubal:
    image: ghcr.io/guillevc/yubal:latest
    container_name: yubal
    ports:
      - 127.0.0.1:8000:8000
    environment:
      PUID: 1000
      PGID: 1000
      # It has no login: do not publish it beyond this machine
      YUBAL_SCHEDULER_CRON: "0 0 * * *"
      YUBAL_DOWNLOAD_UGC: false
      YUBAL_TZ: UTC
    volumes:
      - ./data:/app/data
      - ./config:/app/config
    restart: unless-stopped
```

**Unraid?** Use the [community Docker template](https://github.com/SerpentDrago/UnraidDockerTemplates/tree/main/yubal) by [@SerpentDrago](https://github.com/SerpentDrago) ([unraid forum thread](https://forums.unraid.net/topic/197157-support-yubal-self-hosted-youtube-music-downloader/)), which uses that image too.

</details>

### ❄️ Nix

The repository is a [flake](https://wiki.nixos.org/wiki/Flakes), for `x86_64-linux` and `aarch64-linux`. It brings ffmpeg, rsgain and Deno along, and the very yt-dlp release pinned in `uv.lock`, as the Docker image does.

**Try it** — the music goes to `~/.local/share/yubal` and the settings to `~/.config/yubal`, unless `YUBAL_DATA` and `YUBAL_CONFIG` say otherwise:

```bash
YUBAL_AUTH_PASSWORD=choose-one nix run github:hearot/yubal-sec
# Open http://localhost:8000

# The command line tool alone
nix run github:hearot/yubal-sec#cli -- --help
```

**NixOS** — add the flake to your inputs and enable the service:

```nix
{
  inputs.yubal.url = "github:hearot/yubal-sec";

  outputs =
    { nixpkgs, yubal, ... }:
    {
      nixosConfigurations.myhost = nixpkgs.lib.nixosSystem {
        modules = [
          yubal.nixosModules.default
          {
            services.yubal = {
              enable = true;
              dataDir = "/srv/music"; # default: /var/lib/yubal/data
              # A file with the password, outside of the Nix store
              # (sops-nix, agenix, or one written by hand)
              auth.passwordFile = "/run/secrets/yubal-password";
              settings = {
                YUBAL_TZ = "Europe/Rome";
                YUBAL_SCHEDULER_CRON = "0 4 * * *";
              };
            };
          }
        ];
      };
    };
}
```

| Option            | Description                                                         | Default               |
| ----------------- | ------------------------------------------------------------------- | --------------------- |
| `enable`          | Run yubal as a systemd service                                      | `false`               |
| `host`            | Address it listens on                                               | `127.0.0.1`           |
| `port`            | Port it listens on                                                  | `8000`                |
| `openFirewall`    | Open the port in the firewall                                       | `false`               |
| `dataDir`         | Music library, readable by everyone for media servers               | `/var/lib/yubal/data` |
| `user` / `group`  | Who yubal runs as, and who owns the library                         | `yubal`               |
| `auth.passwordFile` | File with the password of the web interface                       | `null`                |
| `auth.botKeyFile` | One restricted API key for the download bot | `null` |
| `navidrome.enable` | Run the [separate scan worker](docs/navidrome-worker.md) | `false` |
| `auth.apiKeyFile` | File with API keys set by you, one per line                         | `null`                |
| `auth.enable`     | `false` to run [without a login](#without-a-login)                  | `true`                |
| `settings`        | Any [option](#%EF%B8%8F-configuration), as environment variables    | `{ }`                 |
| `environmentFile` | File with further variables, kept out of the Nix store, for secrets | `null`                |

The settings and the cookies are kept in `/var/lib/yubal/config`, which only yubal can read. The service runs sandboxed by systemd, which hands it the password and the keys as [credentials](https://systemd.io/CREDENTIALS/): they are neither in the Nix store nor in its environment. The module also installs `yubal-api`, to [manage API keys](#api-keys) as root.

**Development** — `nix develop` gives a shell with Python, uv, Bun, ffmpeg, rsgain and Deno. `nix flake check` builds everything, runs the Python tests and starts the service in a virtual machine.

When `web/bun.lock` changes, so does the hash of the web dependencies in [nix/package.nix](nix/package.nix): set `outputHash` to `lib.fakeHash`, build, and copy the hash Nix prints.

## 🔐 Authentication

yubal can queue downloads, show its logs and replace the YouTube cookies it uses: this fork does none of that for who does not identify. There is one user, the owner of the server, and two ways to identify:

- **the password**, for people — it opens a session in the browser, which lasts 30 days without use and 90 at most;
- **API keys**, for programs — the browser extension, a bot, a script.

It is **closed until configured**: without a password, and without a key, every request is refused and the web interface says what to set.

| Variable                   | Description                                                             |
| -------------------------- | ----------------------------------------------------------------------- |
| `YUBAL_AUTH_PASSWORD`      | Password of the web interface                                           |
| `YUBAL_AUTH_PASSWORD_FILE` | A file holding it instead, for Docker or systemd secrets                |
| `YUBAL_API_KEY`            | An API key chosen by you: 32 characters or more, no spaces              |
| `YUBAL_API_KEY_FILE`       | A file with such keys, one per line                                     |
| `YUBAL_BOT_KEY_FILE`       | A separate file with one [restricted bot key](#api-keys)                |
| `YUBAL_IMPORT_KEY_FILE`    | A separate file with one [scan worker key](docs/navidrome-worker.md)    |
| `YUBAL_AUTH`               | `off` to run [without a login](#without-a-login) (default: `on`)        |
| `YUBAL_CORS_ORIGINS`       | Other websites allowed to call the API with a key (default: none)       |
| `YUBAL_ALLOWED_HOSTS`      | Host names yubal answers to, besides `localhost` (default: any)         |

The password is not stored anywhere by yubal, and a wrong one costs time: after five attempts the pauses between them grow, up to 15 minutes. Changing it does not close the sessions that are open: `yubal-api logout-all` does.

### API keys

For a Telegram bot, set `YUBAL_BOT_KEY_FILE` on the API server to a file
containing one unique key (32 or more characters, no whitespace). Give the same
key to the bot. It can read metadata, manage jobs and subscriptions, inspect
library counters and queue a rescan. It has no access to cookie management,
logs, key management or scan acknowledgements.

Set `YUBAL_IMPORT_KEY_FILE` to a separate file for the optional worker. It can
read jobs and pending changes, report scan results and request a rescan. The
Navidrome player key belongs only to that worker. Keep both restricted keys
out of the ordinary API key list. Existing unrestricted keys continue to work
for normal client endpoints. Only a password session can manage keys.

For programs that need an unrestricted key, create one per program under **API keys** (the key icon). The web interface shows the key once and stores only its fingerprint. You can also use the terminal.

```bash
docker compose exec yubal yubal-api keys create "browser extension"   # Docker Compose
sudo yubal-api keys create "browser extension"                        # NixOS
yubal-api keys list
yubal-api keys revoke <id or prefix>
```

A program sends its key with every request, in either header:

```bash
curl -H "Authorization: Bearer yubal_…" http://localhost:8000/api/jobs
curl -H "X-API-Key: yubal_…" http://localhost:8000/api/jobs
```

`X-API-Key` is useful behind a reverse proxy that takes `Authorization` for itself. `GET /api/health` needs no key, `GET /api/sec` identifies yubal-sec, and `GET /api/auth/status` tells a client whether a key is needed and whether the one it sent is valid. The API reference is at `/docs` once logged in.

### Without a login

`YUBAL_AUTH=off` (`services.yubal.auth.enable = false` on NixOS) brings back the behaviour of the original project: no password, no keys. It is meant for the clients that cannot send a key — the extension published by the original author, a script written for yubal — and they work with it unchanged. Whoever can reach the port can then use yubal: keep it on `127.0.0.1` or on a network you trust, never on the internet. The web interface shows a warning while it runs this way.

Run like this, yubal answers only when called by an IP address or a name of the local network (`localhost`, `yubal`, `nas.local`, `music.lan`…). Under any other name, such as the one a reverse proxy serves it at, list that name in `YUBAL_ALLOWED_HOSTS`.

### Websites and reverse proxies

With or without a login, yubal answers to requests made by **its own pages**, by **browser extensions** and by **programs**, and refuses those that another website makes from the browser of someone who can reach it. That protects an instance on your home network from any page you happen to visit, and is why `YUBAL_CORS_ORIGINS` no longer defaults to `["*"]`.

- A reverse proxy must pass the `Host` header on (`proxy_set_header Host $host;` in nginx; Caddy and Traefik do by default), or yubal takes its own pages for another website and refuses them.
- Behind a proxy that terminates TLS, start yubal with `FORWARDED_ALLOW_IPS` set to the address of the proxy, so that it sees the address of the visitors and marks the session cookie as HTTPS-only.
- A website listed in `YUBAL_CORS_ORIGINS` may call the API with an API key, never with the session of a logged-in browser. `["*"]` allows every website to.
- `YUBAL_ALLOWED_HOSTS='["music.example.org"]'` makes yubal refuse requests for any other name. Without a login it is what stops [DNS rebinding](https://en.wikipedia.org/wiki/DNS_rebinding), a website that makes its own name point at your server: that is why, when the list is empty, only addresses and local names are served. With a login such a site gets nowhere, having no session.

## ⚙️ Configuration

| Variable                        | Description                                       | Default (Docker) |
| ------------------------------- | ------------------------------------------------- | ---------------- |
| `PUID`                          | User ID for file ownership                        | `1000`           |
| `PGID`                          | Group ID for file ownership                       | `1000`           |
| `YUBAL_AUDIO_FORMAT`            | `opus`, `mp3`, or `m4a`                           | `opus`           |
| `YUBAL_AUDIO_QUALITY`           | Transcode quality (0=best, 10=worst)              | `0`              |
| `YUBAL_SCHEDULER_ENABLED`       | Enable automatic scheduled sync                   | `true`           |
| `YUBAL_SCHEDULER_CRON`          | Cron schedule for auto-sync                       | `0 0 * * *`      |
| `YUBAL_PLAYLISTS_DIR` | Playlist folder relative to the music directory | `_Playlists` |
| `YUBAL_WORD_SYNCED_LYRICS` | Write available word timings alongside LRC | `false` |
| `YUBAL_LIBRARY_IMPORT_ENABLED` | Persist changes for an authenticated scan worker | `false` |
| `YUBAL_FETCH_LYRICS`            | Fetch lyrics from lrclib.net                      | `true`           |
| `YUBAL_YTMUSIC_LYRICS_FALLBACK` | Fall back to YouTube Music lyrics on lrclib miss  | `true`           |
| `YUBAL_DOWNLOAD_UGC`            | Download user-generated content to `_Unofficial/` | `false`          |
| `YUBAL_REPLAYGAIN`              | Apply track gain; album gain for complete albums  | `true`           |
| `YUBAL_JOB_TIMEOUT_SECONDS`     | Job execution timeout in seconds                  | `1800`           |
| `YUBAL_BASE_PATH`               | URL base path for reverse proxy subfolder         | —                |
| `YUBAL_TZ`                      | Timezone (IANA format)                            | `UTC`            |

<details>
<summary>All options</summary>

| Variable                | Description                         | Default (Docker) |
| ----------------------- | ----------------------------------- | ---------------- |
| `YUBAL_HOST`            | Server bind address                 | `127.0.0.1`      |
| `YUBAL_PORT`            | Server port                         | `8000`           |
| `YUBAL_DATA`            | Music library output                | `/app/data`      |
| `YUBAL_CONFIG`          | Config directory                    | `/app/config`    |
| `YUBAL_LOG_LEVEL`       | `DEBUG`, `INFO`, `WARNING`, `ERROR` | `INFO`           |
| `YUBAL_ASCII_FILENAMES` | Transliterate unicode to ASCII      | `false`          |
| `YUBAL_CORS_ORIGINS`    | Websites allowed to call the API    | `[]`             |
| `YUBAL_ALLOWED_HOSTS`   | Host names yubal answers to         | any              |

</details>

## 🔌 Media Server Integration

The local library index, selective retries, artwork and audio tags work independently of the media server. The table covers multi-artist linking and standard M3U playlists.

| Server        | Artist linking                                                | Playlists |
| ------------- | ------------------------------------------------------------- | :-------: |
| **Navidrome** | ✅ Works out of the box                                       |    ✅     |
| **Jellyfin**  | ⚙️ Enable "Use non-standard artists tags" in library settings |    ✅     |
| **Gonic**     | ⚙️ Set `GONIC_MULTI_VALUE_ARTIST=multi`                       |    ❌     |

✅ Supported · ⚙️ Requires configuration · ❌ Not supported

### Navidrome

> [!TIP]
> **Recommended stack** — **yubal-sec + [Navidrome](https://www.navidrome.org/)**
>
> Listen in Navidrome's web interface or use [Symfonium](https://symfonium.app/) on Android, [Amperfy](https://github.com/BLeeEZ/amperfy) or [Arpeggi](https://github.com/argie-w/Arpeggi-App) on iOS, or [Supersonic](https://github.com/dweymouth/supersonic) on desktop.

Give Navidrome read access to the whole music directory, including `_Playlists`, and enable playlist import. Navidrome can watch the folder directly without shared credentials. You can enable either of these Navidrome-specific features independently.

- **Smart playlists** — In **Subscriptions**, choose presets and sync again. Navidrome applies the generated rules to the source playlist using the playlist owner's favorites and listening history. **Rediscover**, for example, brings back tracks last played more than 90 days ago. See the [library guide](docs/navidrome.md) for setup, word timing and ReplayGain.
- **Automatic scans and verification** — The [scan worker](docs/navidrome-worker.md) waits for downloads to settle, then asks Navidrome to scan the changed folders. Use one scan trigger per library. With **Report Real Path** enabled on the dedicated player and the library root configured, the worker can verify the title, track count and order, including repeated tracks. Set `NAVIDROME_PUBLIC_URL` to get direct links to verified playlists.

<details>
<summary>Playlist visibility in Navidrome</summary>

Imported playlists follow the visibility policy of the server. To share them with all users, set

```bash
ND_DEFAULTPLAYLISTPUBLICVISIBILITY=true
```

See [Navidrome docs](https://www.navidrome.org/docs/usage/configuration/options/).

</details>

<details>
<summary>Jellyfin and Gonic setup</summary>

### Jellyfin

For multi-artist support:

1. **Dashboard → Libraries → Music Library → Manage Library**
2. Check **Use non-standard artists tags**
3. Save and rescan

### Gonic

For artist linking:

```bash
GONIC_MULTI_VALUE_ARTIST=multi
GONIC_MULTI_VALUE_ALBUM_ARTIST=multi
```

M3U playlists are not supported ([pending PR](https://github.com/sentriz/gonic/pull/537)).

</details>

### Library and job API

Authenticated clients can read `GET /api/library/stats` and `GET /api/library/status`.
Counts reflect files observed by yubal-sec, including their last known availability.
The index is local to the config directory. It never crawls the entire library.
`GET /api/library/suggestions?artist=...&title=...` returns review candidates only.
`POST /api/library/rescan` queues an incremental scan when the worker is enabled.

Discover extensions through `GET /api/sec` and its `features` array. The queue
keeps the existing terminal statuses. A completed job can have `outcome=partial`,
`playlist_preserved=true`, and `retryable_tracks` greater than zero. Retry it
with `POST /api/jobs/{job_id}/retry` before clearing the queue. The original
playlist is fetched again and only the failed IDs are eligible for download.
Each job reports `library_changes` separately from download counts. A zero audio
count can still mean updated playlists or lyrics. Import requests survive API
restarts and clearing jobs. Job history and retry selections are in memory.

## 🍪 Cookies (Optional)

Need age-restricted content, private playlists, your **Liked Music** (`list=LM`), or Premium quality? Add your cookies:

1. Export `https://www.youtube.com/` cookies with a browser extension ([yt-dlp guide](https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp))
2. Place at `config/ytdlp/cookies.txt` or upload via the web UI

> [!CAUTION]
> Cookie usage may trigger stricter rate limiting and could put your account at risk. See [#3](https://github.com/guillevc/yubal/issues/3) and [yt-dlp wiki](https://github.com/yt-dlp/yt-dlp/wiki/Extractors#youtube).

## 💜 Support

yubal is free, open-source, and built by its original author, Guillermo Alfonso Varela Chouciño: yubal-sec only adds to it. If it saves you time, consider supporting **his** work:

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/guillevc) [![Sponsor](https://img.shields.io/badge/sponsor-GitHub-ea4aaa?logo=github)](https://github.com/sponsors/guillevc) [![BTC](https://img.shields.io/badge/BTC-on--chain_%26_Lightning-f7931a?logo=bitcoin)](https://guillevc.dev)

A ⭐ to [his repository](https://github.com/guillevc/yubal) also helps others find the project!

## 🙏 Acknowledgments

Built with [yt-dlp](https://github.com/yt-dlp/yt-dlp) and [ytmusicapi](https://github.com/sigma67/ytmusicapi).

yubal is the work of [Guillermo Alfonso Varela Chouciño](https://github.com/guillevc). Thanks to him, and to everyone who's starred, shared, reported bugs, suggested features, or [supported the project](https://ko-fi.com/guillevc) 💝

## 📄 License

Released under the [MIT License](LICENSE), like yubal. The logo is the one of yubal, created by Guillermo Alfonso Varela Chouciño, in other colours.

---

<sub>For personal archiving only. Comply with YouTube's Terms of Service and applicable copyright laws.</sub>
