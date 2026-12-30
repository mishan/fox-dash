# fox-dash

A room dashboard with a fox on it, for a TRMNL 7.5" (OG) DIY kit. A small server at home reads Home Assistant, draws the picture and hands it to the kit, which runs TRMNL's own firmware.

![The dashboard: room and outside readings on either side of a fox, with five devices below](docs/dashboard.png)

**Early days:** it reads Home Assistant and draws the picture, but doesn't talk to the kit yet. [docs/DESIGN.md](docs/DESIGN.md) says what it will do, what it will support, and how.

## Trying it with your Home Assistant

You need [uv](https://docs.astral.sh/uv/).

1. Copy `config.example.toml` to `config.toml` and put your own entities in it.
2. In Home Assistant, add a user who isn't an administrator. Sign in as that user and make a long-lived access token, under the user's profile, Security. Make a folder called `secrets`, and save it there in a file called `token`. Git ignores both files.
3. `uv run fox-dash draw config.toml picture.png`

It only reads: [the design](docs/DESIGN.md#security) lists every request it can make.

## Working on it

You need uv and make.

```sh
make hooks    # once: check formatting, lint and types before each commit
make check    # everything CI runs
make format   # fix formatting and simple lint
uv run fox-dash demo picture.png
```

A test compares `docs/dashboard.png` with what the demo draws, so after changing the drawing, run `uv run fox-dash demo docs/dashboard.png` and look at it.

## License

MIT, see [LICENSE](LICENSE). The Fredoka font in `src/fox_dash/fonts` is under the SIL Open Font License, in `OFL.txt` beside it.
