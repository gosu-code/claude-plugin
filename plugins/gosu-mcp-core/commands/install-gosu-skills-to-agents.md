---
allowed-tools: Bash(find:*), Bash(cp:*), Bash(mkdir:*), Bash(ls:*), Bash(test:*), Bash(rm:*), Bash(chmod:*)
argument-hint: [skill-name] [--help]
description: Install gosu-mcp-core skills to both ~/.agents/skills/ and ~/.codex/skills/
model: haiku
---
Install gosu-mcp-core skills to both ~/.agents/skills/ and ~/.codex/skills/. Skills are reusable bundles with SKILL.md instructions and optional scripts/resources. Usage: `/install-gosu-skills-to-agents [skill-name]` or `/install-gosu-skills-to-agents` to install all.

User prompt: $ARGUMENTS

When $ARGUMENTS contains `--help`, `-h`, or `--usage`, print the usage instructions and stop. Do not proceed further.

1. **COMMAND Arguments Analysis**:

- This command accepts an optional skill name argument to install a specific skill
- If no argument is provided, all available skills will be installed
- Valid skill names: `git-worktree`, `github-pr-utils`
- Extract the skill name from $ARGUMENTS if provided (first non-flag argument)
- If an invalid skill name is provided, display error: "Unknown skill: <name>. Available skills: git-worktree, github-pr-utils"

2. **COMMAND Execution Process**:
  **Phase 1: Verify Plugin Directory**

- Check if the Claude plugin `gosu-mcp-core` directory exists at `~/.claude/plugins/marketplaces/gosu-code/plugins/gosu-mcp-core`
- If directory does not exist, stop execution immediately
  - Display clear message: "Claude plugin directory not found. Please ensure the plugin 'gosu-mcp-core' is installed correctly."
  - Do not proceed to installation phase
- If directory exists, proceed to next phase

  **Phase 2: Prepare Target Directories**

- Install to both target directories, including the original Codex directory for compatibility:
  - `~/.agents/skills/`
  - `~/.codex/skills/`
- Ensure both directories exist: `mkdir -p ~/.agents/skills ~/.codex/skills`
- Verify both directories were created successfully. If either fails, report the affected path and stop.

  **Phase 3: Discover Available Skills**

- List all skill directories: `find ~/.claude/plugins/marketplaces/gosu-code/plugins/gosu-mcp-core/skills -mindepth 1 -maxdepth 1 -type d`
- Expected skills to be found:
  - `git-worktree` - Git worktree management utility
  - `github-pr-utils` - GitHub pull request utilities
- If no skills are found, display message: "No skills found in plugin directory" and stop execution
- If a specific skill name was provided in arguments:
  - Filter to only that skill directory
  - If skill not found, display error: "Skill '<name>' not found" and stop
- Display the skills that will be installed

  **Phase 4: Install Skills**

- For each skill directory found in Phase 3:
  - Extract the skill name (basename of the directory path)
  - Verify the source contains `SKILL.md`. If missing, report the error and skip this skill.
  - For each target directory (`~/.agents/skills` and `~/.codex/skills`), use its expanded absolute path as `<target-dir>`:
    - If `<target-dir>/<skill-name>` exists, display a warning and remove the old version: `rm -rf "<target-dir>/<skill-name>"`
    - Copy the entire skill directory: `cp -r "<source-path>" "<target-dir>/<skill-name>"`
    - Verify the installed skill: `test -f "<target-dir>/<skill-name>/SKILL.md"`
    - If the scripts directory exists, make scripts executable:
      - `find "<target-dir>/<skill-name>/scripts" -type f \( -name "*.py" -o -name "*.sh" \) -exec chmod +x {} \;`
    - If any step fails, report the skill name, target directory and error, then continue with the remaining installations.
    - Display success only after all steps for that destination succeed.

  **Phase 5: Verify Installation**

- Verify every selected skill's `SKILL.md` exists in both target directories.
- Report the successfully installed skills and any failures for each destination separately.
- Count a skill as fully installed only if installation succeeded in both destinations.
- Display a full success summary only if all selected skills were installed to both `~/.agents/skills/` and `~/.codex/skills/`.
- Usage hint: "Use your agent’s skill invocation syntax (e.g., $git-worktree)."

  **Phase 6: Post-Installation Information**

- Display information about available skills:
  - "Available skills:"
  - For each installed skill, show name and description from SKILL.md metadata
- Suggest next steps:
  - "Start or restart Codex CLI or an agent that supports ~/.agents/skills/ to use these skills"
  - "Invoke the skill explicitly using your agent’s supported syntax, or let the agent discover it automatically"

3. **COMMAND Output Directory**:

- This command installs a complete copy of each skill into both `~/.agents/skills/` and `~/.codex/skills/`.
- Each skill is a subdirectory containing:
  - Required: `SKILL.md` (instructions and metadata)
  - Optional: `scripts/` (executable code)
  - Optional: `references/` (documentation)
  - Optional: `assets/` (templates, resources)
- No additional output files are generated

4. **Interactions With Other Claude Slash Commands**:

- No interactions with other slash commands
- Skills installed by this command make their capabilities available to Codex CLI and agents that support ~/.agents/skills/

5. **Interactions With Claude Subagents**:

- No interactions with any Claude subagent

6. **Error Handling**:

- If plugin directory doesn't exist: tell the user to install (or reinstall) the `gosu-mcp-core` plugin
- If skill name is invalid: list available skills
- If target directory creation fails: check permissions and suggest manual creation
- If copy operation fails: display specific error and suggest checking disk space/permissions
- If SKILL.md is missing from a skill: warn user and skip that skill
