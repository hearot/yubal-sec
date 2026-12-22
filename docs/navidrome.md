# Use Yubal with Navidrome

Share Yubal's music directory with Navidrome. A normal library scan can import
the music, artwork, lyrics and playlists without exchanging credentials.
For automatic scans after a batch and a check of the imported track order,
follow the [optional worker guide](navidrome-worker.md).

## Connect the library

1. Give Navidrome read access to Yubal's entire data directory. With the
   [default Compose setup](../compose.yaml), mount the same host directory
   into Navidrome as `./data:/music:ro`. Keep Navidrome's database in a
   separate writable volume.
2. Set `ND_MUSICFOLDER=/music` on Navidrome and leave
   `ND_AUTOIMPORTPLAYLISTS=true`. If you already use `ND_PLAYLISTSPATH`,
   include Yubal's playlist folder relative to the library root. Leaving
   this filter unset lets Navidrome find playlists anywhere in the library.
   See [Navidrome configuration](https://www.navidrome.org/docs/usage/configuration/options/).
3. Sync a playlist in Yubal, then run a quick scan in Navidrome. Look for the
   source title under **Playlists**. If the music appears without the playlist,
   check the folder filter, playlist ownership and visibility.

Yubal writes UTF-8 playlists with paths relative to their location. Keep
the directory structure intact even if the two services use different
mount points. A typical library looks like this.

```text
Artist/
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

Set these variables on the **Yubal server**. With Compose, add them to the
service's `environment` block and recreate the container. This example keeps
the default playlist folder and enables word timing.

```yaml
YUBAL_PLAYLISTS_DIR: "_Playlists"
YUBAL_FETCH_LYRICS: "true"
YUBAL_WORD_SYNCED_LYRICS: "true"
YUBAL_REPLAYGAIN: "true"
```

**Lyrics.** Yubal saves synced or plain lyrics as `.lrc` when available.
Word timing is off by default. When enabled, a valid LRCLIB Lyricsfile 1.0
response with word timestamps also creates a matching `.yaml`. Existing
lyrics files stay intact. If you customized Navidrome's `ND_LYRICSPRIORITY`,
put `.yaml` before `.lrc`. Word highlighting requires a player that supports
[enhanced lyrics](https://opensubsonic.github.io/docs/endpoints/getlyricsbysongid/).

**ReplayGain.** Enable ReplayGain in your player to use the tags. Yubal
runs `rsgain` by default, using [Opus mode `-o s`](https://github.com/complexlogic/rsgain#opus-files).
When a download completes an album, previously verified tracks can join
the new files in the album gain calculation. An unchanged sync skips this
step. A library rescan alone cannot correct older gain tags.

**Smart playlists.** In **Subscriptions**, open **Smart playlists**, choose
one or more presets and select **Save**. Sync the subscription again. Each
preset creates an `.nsp` beside the source M3U and uses the Navidrome
playlist owner's listening history or favorites. The owner needs access to
the [referenced playlist](https://www.navidrome.org/docs/usage/features/smart-playlists/).

| Preset | Tracks from the source playlist |
| --- | --- |
| Never played | No recorded plays |
| Favorites | Marked as loved |
| Rediscover | Played before, with no plays in the last 90 days |

Clearing a preset removes its unchanged generated file on the next successful
sync. Yubal leaves locally edited rules alone. A one-off download keeps the
subscription's existing selection.

## What changes on sync

- A source rename updates the display title while keeping the original M3U
  and JPEG paths. Yubal preserves track order and repeated entries. Removing
  a track from the source playlist leaves its audio on disk.
- **Previous playlist preserved** means an incomplete sync kept the previous
  M3U. A first sync can export only the available tracks. Use **Retry failed**
  to fetch recoverable failures, then scan again. Unavailable tracks and
  authentication failures need a source or access change.
- Albums normally skip M3U export. Yubal saves `cover.jpg` when the album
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
