# fox-dash

A room dashboard with a fox on it, for a TRMNL 7.5" (OG) DIY kit. A small server at home reads Home Assistant, draws the picture and hands it to the kit, which runs TRMNL's own firmware.

![The dashboard: room and outside readings on either side of a fox, with five devices below](docs/dashboard.png)

**Early days:** it can draw the picture above from made-up data, but doesn't read Home Assistant or talk to the kit yet. [docs/DESIGN.md](docs/DESIGN.md) says what it will do, what it will support, and how.

## Working on it

You need [uv](https://docs.astral.sh/uv/) and make.

```sh
make hooks    # once: check formatting, lint and types before each commit
make check    # everything CI runs
make format   # fix formatting and simple lint
uv run fox-dash demo picture.png
```

A test compares `docs/dashboard.png` with what the demo draws, so after changing the drawing, run `uv run fox-dash demo docs/dashboard.png` and look at it.

## License

MIT, see [LICENSE](LICENSE). The Fredoka font in `src/fox_dash/fonts` is under the SIL Open Font License, in `OFL.txt` beside it.
