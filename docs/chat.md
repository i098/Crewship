# Chat clients

The `chat` profile installs two terminal chat clients.
See [Profiles](configuration.md#profiles) for its default and selection.
Each client runs in its own Herdr tab.

For a shared message board on GitHub, see the optional [GitHub board](github-board.md).

| Client | Command | Source |
| --- | --- | --- |
| [Concord](https://github.com/chojs23/concord) (Discord) | `concord` | The latest release, `concord-<arch>-unknown-linux-gnu.tar.xz` |
| [slk](https://github.com/gammons/slk) (Slack) | `slk` | The latest release, `slk_<version>_linux_<arch>.tar.gz` |

Every apply installs the latest release of each client. It verifies each download against the SHA-256 that GitHub publishes for the release asset, and links the command into `~/.local/bin`. Apply also installs the shared libraries that the Concord binary needs: `libegl1`, `libpipewire-0.3-0t64`, `libva2` and `libva-drm2`. Every host already gets `libasound2t64` with the headless browser libraries. Apply does not install `xdg-desktop-portal`, because Concord uses it only for screen capture.

Apply does not replace a command that you installed by hand. A hand-installed `~/.local/bin/slk` stops apply with `unmanaged command exists`. Remove it, then run apply again. A hand-installed Concord in `~/.cargo/bin` does not stop apply, but it stays on disk: remove it, so that only the managed `~/.local/bin/concord` is left.

## Configuration

Apply writes each config file one time, when the file does not exist:

| File | Source | Setting |
| --- | --- | --- |
| `~/.config/concord/config.toml` | [`blueprint/config/concord.toml`](../blueprint/config/concord.toml) | `[display] image_protocol = "kitty"` |
| `~/.config/slk/config.toml` | [`blueprint/config/slk.toml`](../blueprint/config/slk.toml) | `[appearance] image_protocol = "kitty"` |

After that, the client owns the file, and apply does not change it. slk adds a `[workspaces.<name>]` block for each workspace that you sign in to. These blocks belong to the operator and stay out of this repository. To get the recipe settings again, remove the file and run apply.

The `kitty` setting sends images as kitty graphics. WezTerm, kitty and Ghostty show them. For images over mosh, see [Over mosh](herdr.md#over-mosh).

## Read notices

Apply puts a small wrapper at `~/.local/bin/slk`. When an agent runs `slk export`, the wrapper sends an `fm-imessage` text for the first read in a window of 30 minutes: `slk read: <agent> read <workspace> <channel> (1 read)`. When an agent opens the bare `slk` TUI, the text is `slk read: <agent> opened the Slack TUI`. The agent is `FM_TASK_ID`, `FM_TASK`, or the name of `FM_HOME`. The text holds no message content. The window is separate for each agent, workspace and channel. It starts with that text, and more reads do not move it. The other reads in a window send no text. The next text states the number of reads since the last text, for example `(3 reads)`. The wrapper sends each text in the background, so it never delays `slk`. Every other `slk` command, such as `--list-workspaces`, `--dump-sections`, `--version`, `--help`, `--add-workspace` and `--remove-workspace`, passes through unchanged, and a failed or missing `fm-imessage` never changes the `slk` result.

## Headless Discord

Concord has no command line, daemon or headless mode, so it needs a running TUI. Apply also installs `~/.local/bin/discord`, which needs no TUI. It reads the login that Concord saved in `~/.local/state/concord/credentials.toml`. It refuses a file that group or others can read, and it never prints or writes the token.

| Command | Action |
| --- | --- |
| `discord channels` | List the DM channels with their ids. |
| `discord read CHANNEL_ID [-n N]` | Print the last N messages, oldest first. |
| `discord mentions [-n N]` | Print the last N messages that mention the account. |
| `discord send CHANNEL_ID TEXT` or `-f FILE` | Send one message. `--dry-run` sends nothing. |

The Concord desktop notifications still need a running Concord. Use `discord mentions` when no Concord runs.

## Start the clients

Open a Herdr tab for each client, and start `concord` or `slk` in it. The Herdr server keeps the tabs and the clients when you detach.

## Sign in

The logins are not part of the recipe. Do not put a chat token in this repository, in `.local/host.yml`, or in a unit file. A new host needs a new sign-in; do not copy a login from an old host.

- **Concord** keeps its own login. Sign in on its login screen. Concord saves the login in the system keychain when one is available, and otherwise in `~/.local/state/concord/`.
- **slk** reads the login from the Slack desktop app on the same machine: run `slk --add-workspace` and select the workspaces. A server does not have the Slack desktop app. On a server, the saved login in `~/.local/share/slk/tokens/` comes from the operator's own signed-in Slack session in a browser. That procedure stays with the operator and is not in this repository.
