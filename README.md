# fox-dash

A room dashboard with a fox on it, for a TRMNL 7.5" (OG) DIY kit. A small server at home reads Home Assistant, draws the picture and hands it to the kit, which runs TRMNL's own firmware.

![The dashboard: room and outside readings on either side of a fox, with five devices below](docs/dashboard.png)

**Early days:** it runs, and works with the kit's released firmware in TRMNL's simulator. It hasn't been tried on a real kit yet. [docs/DESIGN.md](docs/DESIGN.md) says what it will do, what it will support, and how.

## Trying it with your Home Assistant

You need [uv](https://docs.astral.sh/uv/).

1. Copy `config.example.toml` to `config.toml` and put your own entities in it.
2. In Home Assistant, add a user who isn't an administrator. Sign in as that user and make a long-lived access token, under the user's profile, Security. Make a folder called `secrets`, and save it there in a file called `token`. Git ignores both files.
3. `uv run fox-dash draw config.toml picture.png`

It only reads: [the design](docs/DESIGN.md#security) lists every request it can make.

## Giving it to the kit

1. `uv run fox-dash serve config.toml`, on a machine that is always on. It makes a key for the kit in `secrets/kit-key`; keep that file.
2. Turn the kit on, join the Wi-Fi network it makes, and open its settings. Choose your own Wi-Fi, and under the custom server enter `http://` and that machine's address and port, such as `http://192.0.2.10:8080`.
3. The kit's screen shows a line with its MAC address. Put that line under `[kit]` in the config, start the server again and press KEY1. A kit that was used before resets itself once, and has to be set up a second time. A kit that doesn't show the line is named in the server's log.

Only use it on a home network you trust: the kit and the server talk without encryption.

## Keeping it running

On Linux with systemd, as your own user, not root:

```sh
uv tool install .
mkdir -p ~/.config/fox-dash ~/.config/systemd/user
cp -r config.toml secrets ~/.config/fox-dash/    # and art, if you have drawings of your own
chmod -R go= ~/.config/fox-dash                 # the token is in there
cp fox-dash.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now fox-dash
loginctl enable-linger                           # so that it runs while you're logged out
```

- It now reads the copy in `~/.config/fox-dash`. After changing that, `systemctl --user restart fox-dash`.
- `journalctl --user -u fox-dash` shows its log, with any mistake in the config.
- To update, `git pull`, `uv tool install --reinstall .`, and restart it.
- The kit has to reach the server's port, 8080 unless you changed it, so let it through a firewall.

## Working on it

You need uv and make.

```sh
make hooks      # once: check formatting, lint and types before each commit
make check      # formatting, lint, types and tests
make simulator  # the kit's own firmware against the server; downloads about 40 MB once
make format     # fix formatting and simple lint
uv run fox-dash demo picture.png
```

A test compares `docs/dashboard.png` with what the demo draws, so after changing the drawing, run `uv run fox-dash demo docs/dashboard.png` and look at it. `--date 2026-10-31`, `--time 23:30` and `--weather snow` draw the fox for that moment, and work with `draw` too.

## License

MIT, see [LICENSE](LICENSE). The Fredoka font in `src/fox_dash/fonts` is under the SIL Open Font License, in `OFL.txt` beside it.
