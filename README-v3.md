# PorqueFi Home Observatory v3.0 — Party & Agent Edition

Cumulative upgrade of v2.0. Stop the current process (Ctrl+C). The ZIP does not include a database or caches. Back up the stopped database and your config files first; ZIP overwrites bundled JSON configs, not SQLite scene settings or monitoring history.

```bash
cd ~/github/porquefi && cp -p devices.json devices.json.pre-v3 && cp -p home-devices.json home-devices.json.pre-v3 && if [ -f sonos.sqlite3 ]; then cp -p sonos.sqlite3 sonos.sqlite3.pre-v3; fi
unzip -o ~/Downloads/sonos-monitor-v3.0.zip -d ~/github/ && python3 ~/github/porquefi/monitor.py --enable-controls --discover-lan
```

Open http://127.0.0.1:8765 and hard refresh (Cmd+Shift+R). Python 3.10+; main dashboard remains standard library only. Optional MCP needs Python 3.10+ and its separate environment.

## Party scenes

Six editable presets come preloaded. Defaults are suggestions, not measured ideal volumes. Edit source room, included rooms and volumes, then save. Scenes apply only on an explicit click and confirmation; no scheduling or autoplay on startup. Use **Load Sonos favorites** to bind a saved favorite to a scene. If no favorite is selected, the source room's transport is left unchanged (if idle, start music manually). Select a currently playing coordinator to distribute existing music. A preset won't silently start a random playlist.

| Scene | Source | Default rooms & volume |
|---|---|---|
| Soup Sunday | Dining Room | Dining 18, Family Room 16, Porch 12 |
| Pool Party | Porch | Porch 24, Garage Door 15, Family Room 12 |
| Dinner Party | Dining Room | Dining 12, Family Room 10 |
| Whole House | Family Room | Garage 12, Porch 16, Family Room 14, Dining 14, Family Room Soundbar 10, Third Floor Arc 12 |
| Morning | Family Room | Family Room 9, Dining 8 |
| Evening | Family Room | Family Room 8, Dining 6 |

Groups and volumes are applied only to primary rooms; surrounds/Sub remain bonded. Two independent speakers in the same room may create unwanted overlap. Edit Whole House to exclude the Family Room Soundbar if desired. Use volume 0–50 in the scene editor and mixer. The existing individual-room deck allows up to 100 with a confirmation above 50. Master volume sets selected rooms to the **same absolute level**, not a relative adjustment. Groups are checked using current Sonos topology; an unselected room in a group coordinated by a selected room causes the preset to refuse instead of disrupting it. If the source room is a follower, select its coordinator or ungroup it first. Commands are not atomic: failure may leave changed volumes or partially formed groups. Check the Sonos app before retrying; no automatic rollback. The group result is checked against Sonos topology, not audible playback.

## Favorites and playlists

Save music in Sonos Favorites in the official app, then load favorites from the room selector. The app reads the household's ContentDirectory `FV:2`. It uses returned favorite resources and metadata only, without storing streaming URLs. Radio/direct streams use SetAVTransportURI; queue items append (do not clear the existing queue) and seek to the first added track. Some favorites are navigational or not playable through the local API; rejected actions display errors. Live radio may not support Next/Previous. Firmware and streaming service behavior must be tested in your actual home. Group/ungroup uses Sonos UPnP commands; firmware may refuse or not implement them. The app verifies group membership after changes.

## Home Assistant integration (optional, read-only)

First install/configure Home Assistant separately and add the supported Ecobee or other sensor integration. Identify real entity IDs in Developer Tools > States and create a long-lived access token for the least-privileged suitable HA user. Do not paste credentials into chat or commit them. Use HTTPS or a trusted local network; HTTP sends the bearer token unencrypted on that LAN. Set environment variables before launching:

```zsh
export PORQUEFI_HA_URL='http://homeassistant.local:8123'
export PORQUEFI_HA_ENTITIES='climate.main_floor,climate.second_floor,climate.third_floor'
read -rs 'PORQUEFI_HA_TOKEN?Paste Home Assistant token: '; echo; export PORQUEFI_HA_TOKEN
python3 ~/github/porquefi/monitor.py --enable-controls --discover-lan
```

Entity IDs above are examples, not verified. The Home tab shows state, temperature, humidity and setpoint when exposed; no thermostat write operations. It uses only explicitly allowlisted `sensor.*` and `climate.*` entities, caches results for 30 seconds and disables HA reads in demo or non-loopback mode. Token stays in the collector process, never in browser or MCP response. Until configured, the dashboard says so; Ecobee ICMP monitoring is still available. Inventory labels are stored in SQLite by IP; they are local notes, not Google Home names. An IP may be reassigned, so verify before relying on labels.

## MCP: bring your own agent

Run the collector locally as above. Install optional SDK:

```bash
cd ~/github/porquefi && python3 -m venv .venv-mcp && .venv-mcp/bin/python -m pip install -r requirements-mcp.txt
```

Merge `cursor-mcp.example.json` into Cursor's MCP settings or `.cursor/mcp.json` (do not overwrite other servers). Set the Python path if you installed elsewhere. Claude Desktop or another local stdio MCP client can use the same command and args in its own configuration. The collector must remain running. The optional MCP process uses localhost only; it does not connect the ChatGPT cloud directly or expose a public endpoint. For ChatGPT remote access, a separately configured authenticated MCP transport/bridge is needed. No tunnel is created by this release.

Tools: `sonos_health`, `now_playing`, `home_health`, `climate_status`, `list_music_scenes`. By default, MCP is read-only. To explicitly enable agent scene activation, add `"PORQUEFI_MCP_CONTROLS": "1"` to the MCP client environment and require human approval for each tool call in the client; never enable unattended approval. This exposes `apply_music_scene` for existing scene IDs only, requires the collector's `--enable-controls`, and uses its same local CSRF token/Origin protections. No arbitrary SOAP, shell, network scanning, HA writes or volume API is exposed to agents. The MCP client approval mechanism is external to the adapter.

Example prompts: “Which speaker had the worst reachability today?” “What is playing in the house?” “Show me the Soup Sunday preset without applying it.”

## Validation and limits

See test_v3.py for simulated grouping/favorites/mixer and preservation tests. Local speaker, Home Assistant and MCP client live validation is required; no direct access to your LAN in the build environment. Existing v2.0 SNR collection is experimental; retro equalizer remains decorative. The older README describes core features, flags and history. No cloud subscription is introduced.
