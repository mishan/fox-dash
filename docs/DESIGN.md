# Design

A home server that reads Home Assistant (HA), draws a room dashboard with a fox on it, and serves the picture to a TRMNL e-paper kit running TRMNL's own firmware.

## What it supports

| | Version 1 | Not planned until someone needs it |
|---|---|---|
| Data | Home Assistant | other sources |
| Text | Latin letters; others, and emoji, are left out | more fonts |
| Panel | 800x480, black and white | other sizes, gray, color |
| Kits | one per server | several |
| Layout | one room: readings, weather, five tiles | a layout editor |
| Art | packs with a scene per season, holiday, part of the day or kind of weather | downloading packs |
| Control | none, status only | buttons, as a later step |

Two things are meant to be extended without touching the code: the **config file** (which entities, names, icons) and **art packs** (a folder of drawings). Everything else is ordinary code behind small interfaces.

## Parts

```mermaid
flowchart LR
  HA[Home Assistant] -->|read| S[source: HA] --> N[snapshot] --> R[renderer] --> P[current picture]
  A[art pack] --> R
  K[kit] <-->|TRMNL protocol| W[web server] --> P
  K -.->|battery voltage| C[cadence] -.->|seconds to sleep| W
```

- **Source** turns HA states into a **snapshot**: plain values already rounded for display. Nothing after it knows about HA. The title comes from the config, and the kit's battery is added by the web server.
- **Renderer** fills an SVG template from the snapshot and a scene, draws it with resvg and thresholds it to a 1-bit PNG.
- **Web server** answers `/api/setup`, `/api/display`, `/api/log` and the picture itself.
- **Cadence** decides how long the kit sleeps.

A background loop polls HA every 10 seconds, asking for the time zone first so that a refused token is refused once (forecast and history every 10 minutes) and draws only when the snapshot changes. The kit's request never waits on HA, which keeps its radio on for as short a time as possible.

## Config

One TOML file, kept out of git, with an example in the repo. The HA token is in a separate file.

```toml
title = "Fox Den"

[home_assistant]
url = "http://homeassistant.local:8123"
token_file = "secrets/token"

[room]
temperature = ["sensor.room_temperature"]
humidity = ["sensor.room_humidity"]
co2 = ["sensor.room_co2", { entity = "sensor.room_eco2", estimated = true }]

[outside]
temperature = ["sensor.garden_temperature"]
precipitation = ["sensor.garden_precipitation_type"]   # optional: none, rain, hail or rain_hail
weather = "weather.home"

[[tile]]
entity = "light.room"
name = "Main lights"
icon = "lamp"

[server]
port = 8080

[kit]
mac = "AA:BB:CC:DD:EE:FF"
power = "auto"            # auto (a guess, see Cadence), plugged or battery
plugged_seconds = 30      # 15 or more
battery_seconds = 900

[art]
pack = "fox"              # one that comes with it, or your own folder beside the config
hot = 85                  # optional, in HA's unit

[art.hours]               # when each part of the day starts
morning = "06:00"
day = "09:00"
bedtime = "21:00"
asleep = "23:00"

[[art.scene]]             # your own, over the pack's
file = "art/welcome.svg"
from = "05-03"
to = "05-03"
title = "Welcome home!" # in place of the usual title
```

A reading is a list: the first entity with a usable value wins. An estimated CO2 is labeled eCO2. A tile shows a light, switch, fan, cover, binary sensor or input boolean. HA has a word of its own only for a clear night, so `sun.sun` decides whether a sunny or partly cloudy hour gets the moon. A weather station's precipitation type overrules the forecast about now: rain shows at once, and stops showing after 10 dry minutes. It can't rule out snow, which some stations don't sense. A mistake in the config stops the server at startup, with a message naming the key or the file.

## Art packs

A pack is a folder: one SVG per scene, and a `pack.toml` saying when each is shown.

```toml
default = "plain.svg"
[[scene]]
file = "autumn.svg"
from = "09-22"
to = "12-20"
[[scene]]
file = "halloween.svg"
from = "10-24"
to = "10-31"
all_day = true
[[mood]]
file = "asleep.svg"
when = ["asleep"]
[[mood]]
file = "rain.svg"
when = ["rain"]
```

- A mood is shown instead of the day's scene when any word in its `when` fits: a part of the day (`morning`, `day`, `bedtime`, `asleep`), the weather icon now (`sun`, `moon`, `partly`, `partly-night`, `cloud`, `rain`, `snow`, `storm`, `fog`, `wind`, `unknown`), or `hot`, which is sun at or above the config's `hot`. The pack's first one that fits wins.
- A scene with `all_day` keeps moods away: the pack's holidays have it, and the config's own scenes do unless they say `all_day = false`.
- When several match, the shortest range wins, so a holiday beats its season. It is an error at startup when that leaves two equally short ones.
- The config can add scenes, for a day only one home keeps. They win over the pack's, however short those are.
- The default is for days without a scene, and for when HA hasn't answered and the date isn't known.
- A scene may bring a title, for a pack or the config. It may be longer than the usual one, so such a scene leaves the top left of its box clear, to x 350 and y 60. The fox's own drawings have paw prints there.
- Ranges may cross New Year. The date is local, in HA's time zone.
- A scene draws in a fixed box, 324x320 at (230, 16), between the inside and outside columns, in pure black and white. Its root is an `<svg>` with `viewBox="230 16 324 320"`. Anything past the box is cut off, and its styles and ids stay its own. One that isn't well-formed is an error at startup. It uses a pixel checkerboard for fur, as the panel has no gray.
- Text in a scene needs `font-family="Fredoka"`, the only font there is, and pictures must be embedded. Anything else is left out without a word.
- A scene's file is found beside the `pack.toml` or config that names it. One for 29 February shows only in leap years.
- Scenes are trusted files installed by the owner. The server never fetches them.

## Cadence

This kit does not say whether it is on USB, only its battery voltage. With `power = "auto"` the server guesses from that:

- at or above the high mark, or rising over the last several check-ins: plugged in;
- at or below the low mark, or falling: on battery;
- otherwise, as it was. It starts as battery.

The guess is experimental until measured on the real kit: a full battery just unplugged looks plugged in for a while. `plugged` and `battery` skip the guess. A kit that does send `USB-Connected` is believed.

The firmware has no lower limit, so the config refuses less than 15 seconds. The real period is the interval plus a few seconds awake.

## When a picture changes

| Shown | Changes when |
|---|---|
| Temperatures | the reading is 0.7 degrees or more from the one shown, then to the nearest degree |
| Humidity | it is 2 points or more from the one shown |
| CO2 | it is 40 ppm or more from the one shown, then to the nearest 50 |
| Tiles, weather, date, scene | at once |
| 24-hour line, high and low | each half hour, and with the inside temperature |
| Forecast | on its 10-minute read, if it is different |
| Kit's battery | in quarters |
| "Updated" | with any of these, and after 15 minutes without one, if HA answered |

The gap between the reading and the value shown keeps one that hovers at a boundary from redrawing the panel each time.

Every picture gets a new name, `fox-dash-panel-` and 12 random hex digits: the firmware skips a name it is showing, and it cleans up old pictures by the first 13 characters. The same picture is also given a new name when the kit woke for any reason but its timer, or has reported an error (`/api/log`) or a sleep the server didn't ask for since the last picture. Its screen is covered then, and redrawing a stored picture may reset this kit (trmnl-firmware pull request 975). That answer also asks for a full refresh (`maximum_compatibility`), as a light one leaves the loading screen showing through.

## Talking to the kit

The kit is told its MAC address on its own screen, so the config can leave it out until then.

| Request | Answer | Trap |
|---|---|---|
| `GET /api/setup` | `status: 200`, `api_key`, `friendly_id` | without `status: 200` the kit saves nothing |
| the same, unknown MAC | HTTP 200, `status: 404` and a `message` saying what to configure | the message is dropped if the HTTP status is 404 |
| `GET /api/display` | `status: 0`, `image_url`, `filename`, `refresh_rate` as a number | `status: 500` wipes the kit's Wi-Fi and key; a missing `refresh_rate` becomes 0 |
| the picture | `Content-Type: image/png` | any other type is silently not drawn |

- `image_url` is built from the request's `Host` header. It holds a proof made from the name and the kit's key, as firmware 1.5, which kits have shipped with, asks for the picture without its key.
- The picture can change, or the server restart, between the two requests. Whatever name the right kit asks for, it gets the current picture, as a 404 would put an error on the panel.

## State

In memory: the current picture and its name, the values shown, the power guess and recent voltages. A restart costs one redraw, and in `auto` a spell at the battery interval, so there is no database. The config, the token file and the kit's key file are written once and only read afterwards; the server makes the key on its first run.

## When things fail

| Failure | What the panel shows |
|---|---|
| One entity missing or unavailable | `--` in its place, or a dashed tile for a device |
| No devices in the config | a line saying so, where the tiles go |
| HA unreachable | the last picture, with its old time; after an hour, one more with "No updates since" that time, white on black |
| Only history or the forecast fails, or the user may not read it | the rest as usual; the 24-hour line goes after an hour, and past forecasts drop off |
| HA refuses the token | the same; the server logs it once and waits 15 minutes between tries, so HA does not ban it. It reads a new token when it is started again |
| HA unreachable, or the token refused, since startup | a line saying so, and no date or time, as HA's time zone isn't known |
| The kit isn't the one in the config | an error from the firmware; a new kit shows what to configure. The log says so |
| Drawing fails | the last picture, and an error in the log |
| Server down | the last picture for about an hour, then the firmware's error screen; pressing the button shows the error at once. The kit retries every 5 minutes |
| Kit has an old key | the server tells it to reset, so it forgets that and its Wi-Fi, and has to be set up again. The log says so |

## Security

- The token belongs to a separate, non-admin HA user. That user could still switch things, so the limit is in this code: one HA client, which can make only the requests on a fixed list. They are states, history, the time zone, and one action that only returns data (`weather.get_forecasts`), which needs a user allowed to control the weather entity.
- The token is never logged or sent to the kit.
- The kit talks plain HTTP, and anyone on the network who claims its MAC address can get its key, so this is for a trusted home network only. `/api/log` limits the size of what it accepts.

## Libraries

aiohttp (web server and HA client), pydantic (config), Jinja2 (template), resvg (drawing), Pillow (measuring text, 1-bit PNG), fontTools (which characters the font has). Built here: the snapshot, scene choice, cadence and TRMNL protocol answers.

## Tests

| Principle | Generic check |
|---|---|
| It never changes anything in HA | a fake HA records every request, checked after each test; the suite must have used every one on the list |
| Whatever HA sends, the kit gets a valid answer | generated states, including junk, missing and huge values; good data afterwards must change the picture |
| A picture name never comes back | random sequences of changes, restarts and wakes, including one between the kit's two requests |
| Same snapshot, no redraw | random sequences; the checked run must also contain redraws |
| The token never leaks | searched for in every response and log line, after checking HA received it, with refused and timed-out requests included |
| Every moment has exactly one scene, and every scene its moment | days across the year, every hour, weather and hot or not, for each pack |
| Every scene is drawable | each has black and white inside its box; one that tries to draw past it changes nothing there |

Then the real firmware, in TRMNL's simulator: first setup, a new picture, an unchanged one, and a changed interval. Last, the kit itself: voltage plugged and unplugged, resets on redraws (the simulator cannot show those), and how the panel looks.

## Slices

1. Project skeleton and CI, proven red.
2. Snapshot, layout and renderer, from made-up data.
3. Config and the HA source. Blocked by 2.
4. Web server and cadence, with the simulator run. Blocked by 2.
5. Art packs and the seasonal foxes. Blocked by 2.
6. Running it for real: service file, install guide, voltage marks. Blocked by 3 and 4.
