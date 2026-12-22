# Use yubal-sec with Navidrome

We recommend Navidrome for its support for smart playlists and the option to
check each imported playlist against the tracks yubal-sec exported. Choose how
much of the integration you want.

| Setup | What you get |
| --- | --- |
| yubal-sec alone or with another player | Tagged audio, artwork, lyrics, ReplayGain, relative M3U playlists, local library counts and selective retries. Player support varies. |
| Navidrome with read access to the music folder | Navidrome imports those files and can apply smart playlist rules to each subscription. Its own scanner is enough. The two services exchange no credentials. |
| Navidrome with the [optional worker](navidrome-worker.md) | yubal-sec requests scans after downloads settle. With verification enabled, it checks the imported M3U entries and can link to the matching playlist. |

## Upgrade an existing library

Before upgrading to `v0.11.0-sec.1`, let the queue finish, stop yubal-sec and
back up its config directory. Keep the existing music root and playlist
directory. yubal-sec migrates the subscription database on startup. Existing
subscriptions start with no smart playlists selected. You can keep your
current scan setup.

On **Downloads**, **Indexed library** counts the files yubal-sec has encountered
during downloads and syncs. On an existing library the counts can start at
zero. Sync a subscription to populate the index. yubal-sec checks the requested
video ID and audio format for reuse and inspects a file again if its size
or modification time changed. It discovers missing files when it tries to
reuse them. Scanning Navidrome leaves these counts alone.

Keep the config directory on persistent local storage. It holds
`yubal/yubal.db` for subscriptions, `library-index.sqlite` for the index and,
when the worker is enabled, `library-import.sqlite` for pending scans. If
your music backup filters by extension, include `.yaml` lyrics and any
`.nsp` rules you edit by hand. A successful subscription sync can recreate
missing generated rules.

## Connect the library

1. Give Navidrome read access to yubal-sec's entire data directory. With the
   [default Compose setup](../compose.yaml), mount the same host directory
   into Navidrome as `./data:/music:ro`. If the two Compose files are in
   different directories, use the absolute host path. Keep Navidrome's
   database in a separate writable volume.
2. Set `ND_MUSICFOLDER=/music` on Navidrome and leave
   `ND_AUTOIMPORTPLAYLISTS=true`. If you already use `ND_PLAYLISTSPATH`,
   include yubal-sec's playlist folder relative to the library root. Leaving
   this filter unset lets Navidrome find playlists anywhere in the library.
   See [Navidrome configuration](https://www.navidrome.org/docs/usage/configuration/options/).
3. Sync a playlist in yubal-sec, then run a quick scan in Navidrome. Look for the
   source title under **Playlists**. If the music appears without the playlist,
   check the folder filter, playlist ownership and visibility.

yubal-sec writes UTF-8 playlists with paths relative to their location. Keep
the directory structure intact even if the two services use different
mount points. A typical library looks like this.

```text
Artist/
  artist.jpg
  2026 - Album/
    01 - Song.opus
    01 - Song.lrc
    01 - Song.yaml
    cover.jpg
_Playlists/
  Mix [12345678].m3u
  Mix [12345678].jpg
  Mix [12345678].unplayed.nsp
```

## Choose optional features

Set these variables on the **yubal-sec server**. With Compose, add them to the
service's `environment` block and recreate the container. This example keeps
the default playlist folder and enables word timing.

```yaml
YUBAL_PLAYLISTS_DIR: "_Playlists"
YUBAL_FETCH_LYRICS: "true"
YUBAL_WORD_SYNCED_LYRICS: "true"
YUBAL_REPLAYGAIN: "true"
```

**Lyrics.** yubal-sec saves synced or plain lyrics as `.lrc` when available.
Word timing is off by default. When enabled, a valid LRCLIB Lyricsfile 1.0
response with word timestamps also creates a matching `.yaml`. Existing
lyrics files stay intact. If you customized Navidrome's `ND_LYRICSPRIORITY`,
put `.yaml` before `.lrc`. Word highlighting requires a player that supports
[enhanced lyrics](https://opensubsonic.github.io/docs/endpoints/getlyricsbysongid/).

**ReplayGain.** Enable ReplayGain in your player to use the tags. yubal-sec
runs `rsgain` by default, using [Opus mode `-o s`](https://github.com/complexlogic/rsgain#opus-files).
When a download completes an album, previously verified tracks can join
the new files in the album gain calculation. An unchanged sync skips this
step. A library rescan alone cannot correct older gain tags.

**Smart playlists.** In **Subscriptions**, open **Smart playlists**, choose
one or more presets and select **Save**. Sync the subscription again. Each
preset creates an `.nsp` beside the source M3U and uses the Navidrome
playlist owner's listening history or favorites. Navidrome initially
assigns imported smart playlists to the first administrator. If another
listener's history should drive the rules, change the owner in **Playlists**
and check that the new owner can access the source M3U. See
[visibility and ownership](https://www.navidrome.org/docs/usage/features/smart-playlists/#visibility-and-ownership).

| Preset | Tracks from the source playlist |
| --- | --- |
| Never played | No recorded plays |
| Favorites | Marked as loved |
| Rediscover | Played before, with no plays in the last 90 days |

Clearing a preset removes its unchanged generated file on the next successful
sync. yubal-sec leaves locally edited rules alone. A one-off download keeps the
subscription's existing selection. If you plan to remove the subscription
and its generated rules, clear the presets and sync before unsubscribing.

## What changes on sync

- yubal-sec records the source ID in each M3U. Once recorded, a source rename
  updates the display title while keeping the original M3U and JPEG paths.
  For a playlist from an older version, sync once before renaming it so
  yubal-sec can match its original filename and title. yubal-sec preserves track
  order and repeated entries. Removing a track leaves its audio on disk.
- **Previous playlist preserved** means an incomplete sync kept the previous
  M3U. A first sync can export only the available tracks. Use **Retry failed**
  before clearing the job or restarting yubal-sec. This fetches the source again
  and retries only eligible tracks. Unavailable tracks and authentication
  failures need a source or access change.
- Albums normally skip M3U export. yubal-sec saves `cover.jpg` when the album
  occupies one folder. It respects local artwork and only writes `artist.jpg`
  when the source supplies a portrait for a single identified album artist.
  Track badges, disc numbers, release type and credits depend on source data.
  YouTube IDs use dedicated tags, leaving MusicBrainz IDs intact.

## Verified with Navidrome 0.65.0

An isolated scan of synthetic audio and sidecars produced these results.
Gain values depend on the audio and vary between tracks.

| Check | Observed result |
| --- | --- |
| M3U import | Four entries in order, including a duplicate |
| Never played | Three distinct tracks |
| `getSong` | Explicit flag and credits were present |
| `getSong` → `replayGain.trackGain` | Opus +3.7617 dB, M4A +3.77 dB, MP3 +4.20 dB |
| `getLyricsBySongId` with `enhanced=true` | Two timed cues in one line |
