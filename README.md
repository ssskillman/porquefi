# Sonos Monitor · v1.2

Private, read-only local monitor preconfigured for the nine Sonos components identified on PorqueFi on December 10, 2026. No pip packages, cloud account, Docker, or API key. Python 3.10 or newer.

## Mac quick start

```bash
cd ~/Downloads/sonos-monitor
python3 monitor.py
```

Open http://127.0.0.1:8765 in Chrome. Ctrl+C stops collection. The browser may be closed without stopping the collector; closing Terminal or sleeping the Mac can interrupt collection. Data is stored in `sonos.sqlite3` in the same directory. The first collection may take several seconds.

## Demo (no devices needed)

```bash
python3 monitor.py --demo --interval 10 --port 8766
```

Open http://127.0.0.1:8766. Uses separate `demo.sqlite3` and clearly marked simulated data.

## Raspberry Pi (optional, always-on)

Copy the folder to your Pi, then run `python3 monitor.py` there. To view securely from your Mac, forward the local port over SSH (replace `PI_HOST` with the Pi hostname or IP and use your own username):

```bash
ssh -L 8765:127.0.0.1:8765 YOUR_USER@PI_HOST
```

Open http://127.0.0.1:8765 on the Mac. For permanent collection, install the example systemd service after replacing `YOUR_USER` and the paths with real values. Default bind is loopback; `--host 0.0.0.0` exposes an unauthenticated dashboard to the LAN, so only use it on a trusted private network; do not forward this port to the internet. No authentication is built in.

## How it works

- Every 30 seconds (configurable) concurrently fetches `/xml/device_description.xml` from each configured IP on port 1400. The serial number must match the inventory. HTTP duration includes transfer and parsing, not just network latency. A failed check does not necessarily mean Wi-Fi is disconnected.
- Read-only `GetZoneGroupState` identifies group coordinators; `GetTransportInfo` reports group transport state. Bonded components inherit the parent room's transport state if reachable. If topology or transport requests fail, playback is UNKNOWN. Playing is not proof that sound is audible. v1.1 collects best-effort current track metadata and volume using read-only GetPositionInfo and GetVolume; unsupported fields remain blank.
- Records samples in SQLite; opens an outage after two consecutive failures, starting at the first failure; closes on success. Collector sleep or downtime isn't sampled. Outages can span unobserved gaps and durations are approximations. A single failure still appears in the timeline.
- History shows 60 bins over 1h, 24h, 7d or 30d. Check success is successful checks / observed checks, not continuous uptime. Blank bins mean no samples. Samples kept 90 days. CSV export includes raw observations.
- SNR, channel, band and BSSID are manual baselines from the supplied screenshots. Not live radio telemetry. Individual bonded link quality is unmeasured.
- Devices are identified by their serial rather than ARP MAC because the Arc can proxy for its bonded components. v1.1 tries topology locations and SSDP multicast when a device fails, verifies the serial before adopting a new IP, and restores last successful IPs across restarts. Discovery is best effort and limited to configured /24 networks; if multicast is blocked and topology is unavailable, edit devices.json manually and restart with `--ignore-saved-ips`. Reserve primary IPs if convenient; do not reserve shared-MAC addresses as independent devices.

## Optional flags

`--port 8765`, `--interval 30` (minimum 10), `--config PATH`, `--db PATH`, `--host 127.0.0.1`, `--demo`.

Local protocol references: https://sonos.svrooij.io/services/av-transport.html and https://sonos.svrooij.io/services/zone-group-topology . These are community-documented interfaces, not guaranteed by Sonos across firmware versions.

## Upgrade from v1.0 (Mac)

Stop the old collector with Ctrl+C. From the existing project directory:

```bash
cd /Users/shawn.skillman/github/porquefi
if [ -f sonos.sqlite3 ]; then cp -p sonos.sqlite3 "sonos.sqlite3.v1.0-backup-$(date +%Y%m%d-%H%M%S)"; fi
unzip -o ~/Downloads/sonos-monitor-v1.1.zip -d ..
python3 monitor.py
```

The archive contains no database. Existing samples and outage history are retained; new tables are created automatically. Back up custom devices.json before extracting if edited. Hard refresh browser if needed.

## v1.1 additions

- One Now Playing card per verified active group, with track title, artist, album, source hint, sampled progress and coordinator volume where reported. Source labels are heuristic; some streaming sources omit metadata.
- Optional album artwork, off by default; when enabled the browser may contact external artwork hosts. Some local/remote images may fail due to browser restrictions.
- Individual primary-room volume (read-only). Bonded volume is not represented as a separate value.
- Playback transition history (not a definitive playback interruption detector) and verified IP change history, both retained for 90 days.
- Best-effort IP rediscovery on failed checks, throttled SSDP once per minute. No network changes or playback commands are sent.
- Live SNR, full playback sessions, collapsible groups and interactive mesh topology are not implemented in this release. Wi-Fi readings remain the original manual baseline.

## v1.1.1 metadata update

Adds Apple Music service ID recognition, GetMediaInfo station fallback, and parsing of tagged radio streamContent (when exposed). Live streams show elapsed time, not song progress. If only station data is available, the app explicitly labels individual song metadata unavailable. No new database schema or dependencies. Metadata error types are displayed without exposing raw stream URIs.

## v1.2 combined release (includes v1.1.2)

Stop the old collector and back up your database and any custom configuration before upgrading. The ZIP contains the application only, no database. All new tables are created with CREATE TABLE IF NOT EXISTS. Existing history remains intact (normal 90-day retention applies).

```bash
unzip -o ~/Downloads/sonos-monitor-v1.2.zip -d /Users/shawn.skillman/github/
python3 ~/github/porquefi/monitor.py
```

Refresh the browser (Cmd+Shift+R). Observability and Music views share the same collector. Artwork is on by default and the setting persists in browser storage. Disable it to prevent further image requests. Supported Apple CDN and local Sonos artwork is cached in `artwork-cache` (up to 150 files, 2 MB per image, seven-day freshness); other artwork uses the original browser URL. The optional Apple lookup checkbox sends artist and album to Apple's public search service when the supplied artwork URL is missing or unsupported; exact album/artist match required. If unavailable, the musical-note placeholder remains. Clear `artwork-cache` to remove cached images. Progress is interpolated from the latest sample, capped at track duration and stops advancing after stale samples. It is not a real-time audio clock.

Wireless probes use the local, firmware-dependent `/status/proc/ath_rincon/status` endpoint every two minutes on reachable primary devices. Only explicitly reported fields and valid operating frequency/channel mappings are displayed as live; noise floor is the first reported valid chain reading, not an SNR estimate. Diagnostic radio channel may not represent the infrastructure link. Live SNR and BSSID may be unavailable. Original screenshot data remains labelled baseline. Topology groups by reported BSSID or baseline BSSID, and known mesh IP associations are inferred, not router-verified. Mesh backhaul is not measured. Latency sparklines show mean successful HTTP latency per time bin, with gaps for missing samples. Possible interruption flags indicate transport loss or failed local checks during a previously playing state; intentional stops and pauses are separately labelled intent unknown. They do not prove audible dropout.

Recently played tracks and sampled listening seconds start at v1.2, not retroactively. Listening time counts consecutive observed PLAYING samples per primary room, not verified audible time, and skips long gaps. Track history records metadata changes or large backward position changes; seeks/repeats may produce additional observations. No external listening-history service is used. Surrounds can be collapsed without stopping collection.

Controls are disabled by default. To explicitly enable local play/pause and room volume controls (Music view):

```bash
python3 ~/github/porquefi/monitor.py --enable-controls
```

Control commands are restricted to loopback, same-origin and token-validated requests, verified device identity, primary devices, and coordinator-only play/pause. They are not enabled in demo mode or LAN binding. No grouping, queue edits, or Wi-Fi changes. A successful command is not proof of audible playback. Use normal Sonos app if unsupported.

Validation: Python and JavaScript syntax, simulated group playback, migration from existing sample schema, listening and deduplication, wireless parsing, and local API smoke test. Browser automation was blocked in the build environment, and live device/streaming/control checks must be done on your LAN.

## v1.2.1 — Retro playback drawers and column sorting

- Click any device row or its chevron to expand the inline playback drawer. Multiple drawers can remain open, and open drawers stay with their device during sorting, filtering and periodic refresh.
- The segmented green/yellow/red LED bars are a **simulated playback animation**, not a live audio spectrum, sound level or beat detector. They animate only when the reachable device reports PLAYING; bonded components inherit transport state. Reduced-motion settings disable the animation.
- Each drawer shows the available track or station, reported transport state, reachability, latest HTTP latency, room volume, SNR (live or baseline), and check success.
- Click any Device health header to sort ascending; click again to reverse. Numeric IP ordering, missing values last, latency trend sorted by period mean, Wi-Fi sorted by channel, SNR sorted by displayed live or baseline measurement. The dropdown includes Room order to restore the default. Sorting preference is stored locally in the browser.
- No database schema change from v1.2. Existing data and optional local-only controls are retained.

## v2.0 — Whole-home Observatory

Cumulative upgrade from v1.2.1. Stop the current collector, back up your SQLite database and any customized `devices.json` before unzipping. The archive does not include a database. All existing Sonos tables are retained; the home collector adds three new tables in the same database.

```sh
unzip -o ~/Downloads/sonos-monitor-v2.0.zip -d ~/github/ && python3 ~/github/porquefi/monitor.py --enable-controls --discover-lan
```

Open `http://127.0.0.1:8765`. Hard-refresh the browser if needed. No additional Python packages. Without `--enable-controls`, the application is read-only. Controls work on localhost only, with origin and token checks. `--discover-lan` is optional and uses your existing Nmap installation without sudo; it scans only `192.168.86.0/24` at most every five minutes. It may miss sleeping devices or not retrieve MAC addresses. Without it, the inventory is based on the host's ARP cache (not proof of current presence). `--no-home` disables the new home collector; `--home-config` accepts an alternate JSON inventory. No background service is installed automatically.

### Music controls

In Music or Observability mode, use the Local Room Controls panel just beneath Now Playing. The active group coordinator is initially selected if known; choose any primary room to control it. Previous, Play, Pause and Next operate on that room's current playback group. The server checks device identity and looks up current group topology before issuing transport commands. Volume affects the selected primary room only (not all grouped rooms, and not separate bonded surrounds); drag and release the slider or use +/- for two-point changes. A confirmation is requested for levels over 50%. Commands are serialized, and an accepted command requests another collection; it does not guarantee audible playback. Radio/live sources and some queues do not support skipping; unsupported commands produce a visible error. No music-service credentials are needed.

### Home mode

19 configured checks: three Ecobees, the Nest router, three known Nest points, three inferred AP candidates, router DNS, internet TCP and seven other smart-home devices. The 60-second collector checks ICMP responses, direct DNS to the router (example.com A record) and TCP to 1.1.1.1:443. These are separate from Sonos identity-verified HTTP checks. It compares ARP cache MAC addresses where configured, but this is not strong identity proof. Devices may ignore ICMP or sleep; no reply is not proof of offline status. Ecobee checks are local reachability only, not Ecobee cloud status, temperature or HVAC control. Mesh devices inferred from MAC patterns are marked candidates. Non-Sonos devices retain their configured IPs, so reserve them or update `home-devices.json` as needed. Only gateway/DNS/internet probes raise home incidents by default; opt in other probes with `"alert":true` after verifying that the device reliably responds. Existing Sonos incidents remain unchanged. History is retained 90 days; optional browser notifications require permission and an open dashboard, not background push. External artwork preferences remain as before; the new internet/DNS checks are network probes, not uploading device inventory.

### Validation / limitations

Python and JavaScript syntax, mocked command routing (including rejection of unsupported skip and out-of-range volume), demo Sonos and home collection, API serving, and mocked browser interaction tests passed. Direct browser access to the local test server was blocked in the build environment; browser interactions were tested against mocked local API responses. Live network probing, streaming-service skip behavior, volume changes and notifications still need validation on your Mac. Existing live wireless telemetry remains experimental. The retro equalizer is simulated, not an audio analyzer.
