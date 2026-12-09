# gosu-claude

Gosu Claude Code Plugins & Marketplace - A collection of plugins that extend Claude Code with specialized agents, skills, commands, and hooks for enhanced coding workflows.

## Features Overview

- **Specialized AI Agents**: Code reviewer, test runner, and dynamic agents
- **GitHub PR Utilities**: Automated PR review comment management and bot feedback processing
- **Git Worktree Management**: Streamlined worktree creation and configuration for isolated development
- **Voice Coding**: Enhanced voice input processing for natural coding sessions
- **MCP Integration**: Direct integration with the Gosu MCP server

## Quick Start

### 1. Add the Gosu Marketplace

Run this slash command in Claude Code to add the `gosu-code` marketplace:

```
/plugin marketplace add gosu-code/claude-plugin
```

### 2. Install Plugins

Install the `gosu-mcp-core` plugin:

```
/plugin install gosu-mcp-core@gosu-code
```

Optional plugin:

```
/plugin install voice-coding@gosu-code
```

### 3. Configure MCP Server (gosu-mcp-core only)

After installing `gosu-mcp-core`, reload plugins, then run install MCP slash command:

```
/reload-plugins
/gosu-mcp-core:install-gosu-model-context-protocol
```

Alternatively, you can install the MCP directly by running this bash command:

```bash
curl -fsSL https://raw.githubusercontent.com/gosu-code/claude-plugin/main/plugins/gosu-mcp-core/scripts/install-gosu-mcp-server.sh | bash
```

**Prerequisites for MCP server installation:**
- GitHub CLI (`gh`) installed and authenticated (`gh auth login`)

## Plugins

### gosu-mcp-core

Core plugin providing essential development workflow tools and integrations with the Gosu MCP server.

**Components:**
- 3 Specialized Agents (code review, test running, dynamic)
- 2 Skills (github-pr-utils, git-worktree)
- 2 Commands (MCP server installation, install skills to Codex CLI)
- 1 Hook (dangerous tool usage blocker)

[View detailed documentation →](plugins/gosu-mcp-core/README.md)

### voice-coding

Enhances voice coding sessions with intelligent prompt processing for natural speech-to-code workflows.

**Components:**
- 1 Hook (voice input prompt enhancer)

[View detailed documentation →](plugins/voice-coding/README.md)

## Usage Examples

### Running Code Reviews

Ask Claude Code to review your code and the gosu-code-reviewer agent will automatically analyze it:

```
Review my TypeScript service class in src/services/user.service.ts for best practices
```

### Managing GitHub PR Comments

Ask Claude Code to Fetch and analyse bot-generated review comments using the `github-pr-utils` skill:

```
Use skill to fetch and analyze GitHub PR #42 comments for bot-generated feedback.
Then for each comment that you disagree with, reply with a polite explanation and resolve the comment.
```

### Creating Git Worktrees

Ask Claude Code to quickly create an isolated worktree environment for a new feature branch:

```
Use skill to create git worktree for branch feature/new-api and open it in a new Code editor window
```

## Troubleshooting

### Plugin Marketplace Not Found

If the marketplace add command fails:
1. Verify you're using a compatible version of Claude Code
2. Check your internet connection
3. Try again after a few minutes

### MCP Server Installation Fails

Common issues and solutions:

**"Not logged in to GitHub"**
- Run `gh auth login` to authenticate with GitHub CLI
- Verify authentication with `gh auth status`



**Permission errors**
- Verify your GitHub token has necessary scopes
- Ensure you have write access to repositories you're working with

### Agent Not Responding

If specialized agents don't activate:
1. Restart Claude Code after plugin installation
2. Verify the MCP server is connected: `claude mcp list`
3. Check for "gosu: ... - ✓ Connected" status

## License

All plugins are licensed under AGPL-3.0. See the LICENSE file in each plugin directory for details.