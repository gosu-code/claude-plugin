---
allowed-tools: Bash(gh auth:*), Bash(claude mcp:*), Bash(uname:*), Bash(test:*), Bash(mkdir:*), Bash(cp:*), Bash(chmod:*), Bash(ls:*), Bash(unzip:*), Bash(rm:*), Bash(head:*), Bash(git lfs version), Bash(git lfs pull:*), Bash(git -C ~/.claude/plugins/marketplaces/gosu-code lfs pull:*), Bash(xattr:*), Bash(codesign:*)
argument-hint: [--help|--update]
description: Install and configure the Gosu MCP server
model: haiku
---
Install and configure the gosu MCP server using the bundled native binaries and GitHub CLI authentication. Usage: `/install-gosu-model-context-protocol`
User prompt: $ARGUMENTS
When $ARGUMENTS contains `--help`, `-h`, or `--usage`, print the usage instructions and stop. Do not proceed further.

1.  **COMMAND Arguments Analysis**:
  - When `--update` is present, treat the command as a reinstall/refresh of the Gosu MCP server binary and Claude MCP registration.
  - When no arguments are provided, execute the full install and verification flow.

2.  **COMMAND Execution Process**:
  - Use the Claude plugin installation directory `~/.claude/plugins/marketplaces/gosu-code/plugins/gosu-mcp-core` as the source of truth for bundled install assets.
  - The expected bundled archive path is `~/.claude/plugins/marketplaces/gosu-code/plugins/gosu-mcp-core/artifacts/gosu-mcp-server-native-binaries.zip`.
  - The installed server path must be `~/.gosu/gosu-mcp-server`.

  **Phase 1: Verify GH Status**
  - Verify if user has already authenticated to GitHub CLI by running `gh auth status`
  - If authentication status shows "not logged in" or any authentication error, stop execution immediately
    - Display clear instructions to the user: "You must authenticate with GitHub CLI first before install this mcp server. Please run: `gh auth login`"
    - Do not proceed to installation phase
  - If authentication status is valid with message similiar to below text, proceed to installation phase:
    ```
    ✓ Logged in to github.com account GithubUserName (/path/to/.config/gh/hosts.yml)
    - Active account: true
    - Git operations protocol: ssh
    - Token: gho_*********************************
    ```
  
  **Phase 2: Install Native Binary**
  - Verify that the plugin directory exists: `test -d ~/.claude/plugins/marketplaces/gosu-code/plugins/gosu-mcp-core`
  - Verify that the bundled archive exists: `test -f ~/.claude/plugins/marketplaces/gosu-code/plugins/gosu-mcp-core/artifacts/gosu-mcp-server-native-binaries.zip`
  - If either path is missing, stop and explain that the gosu-mcp-core plugin installation is incomplete and should be reinstalled.
  - Make sure the archive is the real zip, not a Git LFS pointer (Claude Code's marketplace clone does not download LFS files):
    - Run `head -n 1 ~/.claude/plugins/marketplaces/gosu-code/plugins/gosu-mcp-core/artifacts/gosu-mcp-server-native-binaries.zip`
    - If the output is `version https://git-lfs.github.com/spec/v1`, the file is an LFS pointer. Download the real file:
      - Check that Git LFS is installed with `git lfs version`. If it is missing, stop and tell the user: "Git LFS is required. Install it (e.g. `brew install git-lfs` or `sudo apt install git-lfs`), run `git lfs install`, then re-run this command."
      - Run `git -C ~/.claude/plugins/marketplaces/gosu-code lfs pull --include=plugins/gosu-mcp-core/artifacts/gosu-mcp-server-native-binaries.zip`
      - If `git lfs pull` fails, display the exact error output and stop
    - Verify the archive is a valid zip with `unzip -tq ~/.claude/plugins/marketplaces/gosu-code/plugins/gosu-mcp-core/artifacts/gosu-mcp-server-native-binaries.zip`. If it fails, display the error output and stop.
  - Detect the user platform:
    - Run `uname -s` and map `Darwin` -> `darwin`, `Linux` -> `linux`
    - Run `uname -m` and map `x86_64` or `amd64` -> `amd64`, `arm64` or `aarch64` -> `arm64`
    - If the OS or architecture is unsupported, stop and report the detected values
  - Ensure `~/.gosu` exists before unzip: `mkdir -p ~/.gosu`
  - Unzip the bundled archive flattening paths into `~/.gosu`: `unzip -o -j ~/.claude/plugins/marketplaces/gosu-code/plugins/gosu-mcp-core/artifacts/gosu-mcp-server-native-binaries.zip -d ~/.gosu`
  - Select the binary matching the detected platform directly from `~/.gosu`:
    - `~/.gosu/gosu-mcp-server-darwin-amd64`
    - `~/.gosu/gosu-mcp-server-darwin-arm64`
    - `~/.gosu/gosu-mcp-server-linux-amd64`
    - `~/.gosu/gosu-mcp-server-linux-arm64`
  - Move the selected binary to `~/.gosu/gosu-mcp-server` with `mv -f`, not `cp`: `cp` fails with "Text file busy" while the server is running
  - Apply executable permissions: `chmod +x ~/.gosu/gosu-mcp-server`
  - If the detected platform is `darwin` (MacOS), remove quarantine and ad-hoc sign the binary to allow it to run:
    - Run: `xattr -d com.apple.quarantine ~/.gosu/gosu-mcp-server` (ignore errors if xattr is missing or fails)
    - Run: `codesign --force --deep --sign - ~/.gosu/gosu-mcp-server`
  - Verify the installed binary exists and is executable with `test -x ~/.gosu/gosu-mcp-server`
  - Clean up the unneeded platform-specific binaries: `rm -f ~/.gosu/gosu-mcp-server-darwin-amd64 ~/.gosu/gosu-mcp-server-darwin-arm64 ~/.gosu/gosu-mcp-server-linux-amd64 ~/.gosu/gosu-mcp-server-linux-arm64`
  - If unzip, move, or chmod fails, display the exact error output and stop

  **Phase 3: Configure Claude MCP**
  - Execute this MCP registration command exactly as written, with the single quotes:
    ```bash
    claude mcp add gosu --scope user -- sh -c 'PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin"; GITHUB_PERSONAL_ACCESS_TOKEN=$(gh auth token) || exit 1; export GITHUB_PERSONAL_ACCESS_TOKEN; exec "$HOME/.gosu/gosu-mcp-server" stdio'
    ```
  - It stores no token: `gh` replaces its token every few hours, so the server asks `gh` for the current one at each start. Never pass the token with `--env`.
  - Capture the command output and analyze the response
  - If the output says "MCP server gosu already exists" (in local or user config), do not treat that as success yet
    - Remove the existing user-scoped entry with `claude mcp remove gosu --scope user`
    - Then run the same `claude mcp add` command again
    - If removal or the second add fails, display the full error output and stop
  - Treat only a successful add or re-add as success
  - After a successful add/update attempt, verify with `claude mcp list` to confirm `gosu` is listed among installed MCP servers
    - A healthy entry should reference `.gosu/gosu-mcp-server" stdio` and show a connected status
    - Run `claude mcp list` from the user's project folder, not from the plugin directory: in an untrusted folder it shows "Not checked (folder not trusted)" instead of the real status
    - If `gosu` is listed with a failed status, report the failure output and remind the user to confirm the binary at `~/.gosu/gosu-mcp-server` is executable
  - When a successful MCP connection is confirmed:
    - Display: "Gosu MCP server installed and configured successfully. Please /exit and start `claude` again for changes to take effect."
  - If `claude mcp add` fails, display the full error message and provide focused troubleshooting suggestions:
    - "Verify `gh auth login` has completed successfully"
    - "Confirm `~/.gosu/gosu-mcp-server` exists and is executable"
    - "Re-run `/install-gosu-model-context-protocol --update` to refresh the installed binary"

3.  **COMMAND Output Directory**:
  - This command installs the Gosu MCP server binary to `~/.gosu/gosu-mcp-server`
  - It uses the bundled archive from `~/.claude/plugins/marketplaces/gosu-code/plugins/gosu-mcp-core/artifacts/gosu-mcp-server-native-binaries.zip`
  - No additional project files are produced

4.  **Interactions With Other Claude Slash Commands**:
  - No interactions with other Claude slash commands.

5.  **Interactions With Claude Subagents**:
  - No interactions with any Claude subagent.
