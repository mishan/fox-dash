# fox-dash

A room dashboard with a fox on it, for a TRMNL 7.5" (OG) DIY kit. A small server at home reads Home Assistant, draws the picture and hands it to the kit, which runs TRMNL's own firmware.

![The dashboard: room and outside readings on either side of a fox, with five devices below](mockup/panel.png)

**Early days:** the picture above is a mockup, and the server doesn't exist yet. [docs/DESIGN.md](docs/DESIGN.md) says what it will do, what it will support, and how.

## Working on it

You need [uv](https://docs.astral.sh/uv/) and make.

```sh
make hooks    # once: check formatting, lint and types before each commit
make check    # everything CI runs
make format   # fix formatting and simple lint
uv run fox-dash --version
```

`mockup/render.sh` draws the mockup again; it needs Chromium and ImageMagick.

## License

MIT, see [LICENSE](LICENSE). The Fredoka font in `mockup/fonts` is under the SIL Open Font License, in `mockup/fonts/OFL.txt`.
