# DeskDive — optional third-party performance backend

DeskDive (upstream: https://github.com/lymvista/DeskDive) is an optional native
Rust desktop capture engine. AiDog does not bundle, start automatically or
update it; the owner may install it themselves, or press the explicit
one-click install action which downloads only the pinned official archive
and verifies archive + binary SHA256 before use. When the owner installs it
themselves and verifies its exact binary SHA256, AiDog can route screen
capture through DeskDive's documented stdio MCP `desktop_observe` tool for
lower latency; every safety and approval rule stays in AiDog's own layer.

- Upstream license: MIT OR Apache-2.0.
- Upstream NOTICE is reproduced verbatim in `DeskDive-NOTICE.txt`.
- Supported integration interface: `deskdive mcp --headless` (MCP JSON-RPC
  stdio, protocol 2025-06-18), `desktop_observe`.
- No upstream source or binary is shipped in this repository or in AiDog
  release archives.

## Pinned official v0.5.2 hashes

AiDog ships the hashes of the official v0.5.2 release binaries. A local
binary whose SHA256 matches the pin for this platform is verified without an
extra confirmation. Any other binary is refused until the owner explicitly
confirms that exact hash (`/computer backend trust` or the console's
two-click TRUST THIS HASH button), which is recorded locally at
`<state>/computer/deskdive_trust.json` (0600). Replacing the binary changes
the hash and invalidates that trust.

| Platform | Archive | Archive SHA256 | Binary SHA256 |
|---|---|---|---|
| Windows x64 | `deskdive-x86_64-pc-windows-msvc.zip` | `87f4403df4c82e10c890abe1c32ebd64fa3e3fb4b57b97002eb52a923bbed8b1` | `96de540863c14b409aa19baa416d54d327b4364c24f34cf6990cf51af9ae289e` |
| macOS Apple Silicon | `deskdive-aarch64-apple-darwin.tar.gz` | `39b7b4b2f4fc6ee54da388e56c8c6b6402d407b6d9d515e7a324ca4485aea660` | `0d6f5c4cbd15a966b28c4ee655887aaac4c98fe873fc2bc8d66335fe2dffdefb` |
| macOS Intel | `deskdive-x86_64-apple-darwin.tar.gz` | `da8342d9b557eac54a4fb33fe9269ab3785e5fabfff35c1ecfdcd38ab3b09b1c` | `1a26f16cbff8dbcf00d913abb5a915cd5453cdbde9e81fb2928c8b64a1fe8cf0` |
| Linux x64 | `deskdive-x86_64-unknown-linux-gnu.tar.gz` | `7d0dbf0ce487d5c3bfec9e60d16b667a182611da053cceac690e192612a143ab` | `0320f9597fde6ab68ec900ec0217d9a8eb98436bac6f1c9a110be427a1b81927` |
| Linux ARM64 | `deskdive-aarch64-unknown-linux-gnu.tar.gz` | `77a6618c8ab9582ea781f0b810acf1bae6b96976a5f5be42e274575368e75295` | `d667c62688f17beef99696f106e978795382c0bb45e625f0ddbad131a87ad02f` |

Official archives are published only at https://github.com/lymvista/DeskDive
releases and https://deskdive.dev/.
