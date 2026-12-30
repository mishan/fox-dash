# fox-dash

Read [docs/DESIGN.md](docs/DESIGN.md) before changing behavior, and keep it true.

- CI runs `make check` and `make simulator`; both must pass before a change is done. `make format` fixes formatting.
- Dependencies: `uv add` (`--dev` for tools), and commit `uv.lock`.
- The repo is public. Real names, entity IDs, addresses, hostnames, MAC addresses and tokens stay out of it, tests and examples included. Use made-up ones.
- Nothing may change anything in Home Assistant. A new kind of request goes on the design's list first.
- Tests run headless, silent and off the network, with TMPDIR off the system drive.
- Every task has an issue before work starts.
