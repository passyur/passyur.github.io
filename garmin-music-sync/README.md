# Loading music onto a Garmin watch without a PC

Investigation into building a Connect IQ applet that does MTP over a connection to a
computer or a phone, so playlists can be updated without plugging into Garmin Express
each time.

**Conclusion: the MTP applet cannot be built, but the underlying goal is achievable
through a different, sanctioned mechanism.** This directory holds the findings and a
skeleton of the approach that does work.

> Caveat on sourcing: `developer.garmin.com` and `forums.garmin.com` were unreachable
> from the environment this was researched in, so the API-level claims below were
> verified against Garmin's own published sample code
> ([`garmin/connectiq-apps`](https://github.com/garmin/connectiq-apps/tree/master/audio-provider/monkeymusic))
> and product manuals rather than the API reference. The Connect IQ SDK was likewise
> unreachable, so **no code here has been compiled.** See "Status" at the bottom.

## Why MTP is a dead end

MTP is a USB *device-side* protocol. The watch is the responder — the peripheral — and
something else has to be the USB host. Three independent blockers, any one of which is
fatal:

1. **No API exists.** Monkey C runs in a sandbox whose entire I/O surface is
   `Toybox.Communications` (HTTP and BLE), `Application.Storage` / `Properties`, and
   `Toybox.Media`. There is no USB module, no raw filesystem, no block-device access.
   An applet cannot expose or consume MTP.
2. **Wrong execution context.** When a watch enters MTP mode it is in a firmware-level
   USB mode. Connect IQ apps are not running at that point, so an applet could not be
   the thing serving MTP even if the API existed.
3. **The phone side does not work either.** Garmin watches are MTP responders only,
   never hosts. Reports on USB-OTG to Android are consistently negative, and there is
   no Connect IQ hook to participate regardless.

The original framing inverts the USB roles the hardware actually supports.

## Splitting the goal in two

### Streaming services — already solved, build nothing

The official Spotify Connect IQ app syncs playlists to the watch over Wi-Fi with no PC
and no Garmin Express involved. The same is true of Amazon Music, Deezer and YouTube
Music. Spotify requires Premium for offline sync.

If the actual pain is "I have to re-plug into Garmin Express to change my Spotify
playlist", that is a setup problem, not a missing app.

### Personal MP3s — the real gap, and what this skeleton addresses

Garmin Express over USB is the only official route for your own audio files. Spotify's
local-files feature never propagates to Garmin. This is the genuine unmet need.

The sanctioned path is the `audio-content-provider-app` (ACP) app type. From Garmin's
MonkeyMusic sample manifest:

```xml
<iq:application type="audio-content-provider-app" ...>
    <iq:permissions><iq:uses-permission id="Communications"/></iq:permissions>
```

and its `SyncDelegate`, which downloads arbitrary URLs over Wi-Fi:

```javascript
var options = {:method        => Communications.HTTP_REQUEST_METHOD_GET,
               :responseType  => Communications.HTTP_RESPONSE_CONTENT_TYPE_AUDIO,
               :mediaEncoding => typeStringToEncoding(songInfo[SongInfo.TYPE])};
```

`Media.ENCODING_MP3`, `ENCODING_M4A`, `ENCODING_WAV` and `ENCODING_ADTS` are all
supported. So an applet can pull your music from a server you control, over Wi-Fi,
with no PC in the loop.

## Architecture

```
  phone / NAS / VPS                     watch
  ┌─────────────────┐                   ┌──────────────────────┐
  │ media server    │                   │ ACP applet           │
  │  GET /catalog   │◄──── Wi-Fi ───────│  ConfigureSyncView   │  pick tracks
  │  GET /track/:id │◄──── Wi-Fi ───────│  SyncDelegate        │  download
  └─────────────────┘   (HTTPS req'd)   │  ContentDelegate     │  hand to player
                                        └──────────────────────┘
```

The watch joins the phone's hotspot (or shares a LAN with the server), the sync-config
view lists what the server offers, and `SyncDelegate` downloads the selected tracks
into the app's media sandbox.

## Constraints that will actually bite

- **Wi-Fi only.** ACP sync cannot run over Bluetooth. Garmin's manuals are explicit
  that third-party provider sync requires Wi-Fi. The "over a connection to a phone
  using Garmin Connect" idea does not work over BLE — the phone must provide a hotspot
  or share a network.
- **HTTPS is enforced on hardware.** The simulator can disable it; real devices cannot.
  A phone-local server therefore needs a genuinely valid certificate — self-signed will
  fail. The usual workaround is a public DNS name holding a real cert that resolves to
  a LAN IP. **Budget most of the effort here, not on the Monkey C.**
- **Sandboxed and encrypted.** ACP content is AES-encrypted into a per-app sandbox. The
  applet cannot read or manage the "My Music" folder Garmin Express writes to, and
  Garmin Express cannot see the applet's content. Tracks appear as a *separate
  provider* in the media player rather than merged into the local library. If a single
  unified library is the requirement, this approach does not deliver it.
- **Music-capable watches only.**
- **First install still needs USB** (or a Connect IQ Store install) to get the `.prg`
  onto the watch — once, not per-playlist.
- **Store distribution is unresolved.** Whether Garmin gates ACP apps behind approval
  beyond ordinary store review could not be confirmed from reachable sources. Personal
  sideloading sidesteps the question.

## Layout

| Path | What it is |
| --- | --- |
| `applet/manifest.xml` | ACP app manifest — app type and `Communications` permission |
| `applet/source/Constants.mc` | Object-store keys and server URL |
| `applet/source/App.mc` | `AudioContentProviderApp` entry point and delegate wiring |
| `applet/source/SyncDelegate.mc` | The interesting part — catalog fetch and track download |
| `applet/source/ContentDelegate.mc` | Playback-side plumbing handed to the media player |
| `server/server.py` | Minimal catalog + range-capable media server |

## Status

**Nothing here has been compiled or run on hardware.** The Connect IQ SDK was not
obtainable in the environment where this was written (`developer.garmin.com` and
`sdk.garmin.com` both blocked, no `monkeyc` on PATH). The Monkey C is structurally
modelled on Garmin's MonkeyMusic sample rather than written from the API reference, so
treat it as a design sketch to compile and iterate on, not as working code.

Before it can run you must at minimum:

1. Generate a real application UUID for `manifest.xml` (the SDK's app-ID generator).
2. Set `Constants.PROVIDER_URL` to your server.
3. Fill in the `products` list with the devices you actually own.
4. Solve the HTTPS certificate problem described above.
