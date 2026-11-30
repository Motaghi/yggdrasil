# Security

Yggdrasil lets agents commit, push branches, write to the tracker and raise alerts on their own. This page says what the guards do, how, and where they stop.

## Threat model

The guards in this version are **accident guards**. They are built for an agent that misreads its role, drifts off course or takes a shortcut, and they make the common wrong moves fail loudly.

They are **not containment**. They do not hold back a deliberately hostile agent, and they do not hold back an agent that follows instructions planted in text it reads: a web page, a file in the repo, a tracker record or a message. Prompt injection is outside what this version defends against. A planted instruction can use any of the bypasses under [Known gaps](#known-gaps).

The reason is architectural. Agents run as your own OS user, and the checks are mostly text matching on shell commands. Containment needs a broker running as a separate OS user, which owns credentials and approvals, plus an OS sandbox around every agent. That is planned for a later release.

Codex builders are held more firmly. On macOS a Codex builder is held by Codex's sandbox, its relay and the receive step: it should not be able to write outside its box, change another lane or the home's git folder, or run a `ygg` command its relay does not carry. This is proved on macOS only. What a Codex builder reads, the credentials it can reach, and prompt injection of the agent itself stay out of scope.

Until then:

- run Yggdrasil on work that is backed up and not confidential;
- run it in an OS account or machine that holds no credentials you don't want agents to use (cloud keys, SSH keys to other systems, password managers, signed-in browsers);
- give agents only repositories that GitHub branch protection backs up (see [Main is protected by the server](#main-is-protected-by-the-server));
- watch what it does, and keep the stop command at hand.

## What the code checks

These checks run inside `ygg` itself, for every command.

- **Identity.** Every session the conductor starts has `YGG_NODE` and `YGG_ACTIVATION` set. With `YGG_NODE` set, its `--from` and `--as` must be itself or one of its registered children, or the command is refused.
- **Commands reserved for you.** These are refused (exit 3) in an agent session: when `YGG_NODE` or `YGG_ACTIVATION` is set, or the command runs inside an agent's worktree (a folder under a `.ygg-managed` marker). Two use a narrower test: `node add --role su` and `backlog order --theme` check only `YGG_NODE`. `node release` and `node reset` also refuse when `YGG_NODE` is `l1`, the main session's own name. The commands are:
  - approvals and decisions: `decide`, `pid approve`, `pid reject`, `pid work-ahead`, `stage approve`, `stage reject`, `stage end` in your form (without `--within-tolerance` and `--report`; a project manager's form with both is allowed), `exception decide`, `morning-go decide` and `ruling record`;
  - standing permissions: `envelope grant`, `envelope revoke`, `relay grant`, `relay revoke`, and every `agents` command (`allow-standard`, `allow-minimal`, `revoke`, `revoke-minimal`);
  - setting things up: `init`, `programme create`, `project create`, `project shape`, `project close`, `node add --role reviewer`, `node add --role su` (agents may add other nodes only beneath themselves), and `backlog order --theme`;
  - repairs and settling: `node release`, `node reset`, `review retry`, `review drop`, `wp cancel --finish`, and every `t3` command (today that is `t3 settle`);
  - main and safety: `merge main`, `stop` and `resume` (`attach`, with or without `--takeover`, and `detach` are refused too, as commands that drive sessions: see the next item);
  - sign-in: every `codex` command (`codex login`, `codex status`, `codex logout`);
  - other: `dashboard serve`, `demo` (and `demo --cleanup`), and `send` without `--from` (your short form for messaging a node).
- **Commands that start or drive sessions.** `launch`, `_supervise`, `conductor`, `heimdall`, `rehydrate`, `event`, `attach` and `detach` are refused in the same way, so an agent can't start other agents, run the conductor or feed it events.
- **Judgements are recorded by their author.** Criteria, review, acceptance and rejection records are refused when a session writes them in another node's name, including its own child's. Each records the caller that actually ran the command.
- **Reads are scoped.** `ygg status` and `ygg pending`, run from an agent session, show only that session's programme.
- **Message rules.** Who may message whom, and the ban on messages across domains, are checked on every `ygg send`.
- **Whose approvals count.** When state is rebuilt from the tracker, an approval counts only if its `actor` is in `authority.actors` (by default `user`). Approval-shaped records from other actors are ignored and listed under `ignored_authority` in `ygg status --json`. The `actor` field is a plain value in a file, which anyone who can write that file can set: see [Known gaps](#known-gaps).
- **Agent environment.** A headless agent's environment is built from an allowlist: system basics, locale, proxy and certificate settings, `SSH_AUTH_SOCK`, Yggdrasil's own variables except the withheld ones in the next item, and the credentials of the AI tool being started. Other credentials in your environment (for example `GH_TOKEN` or cloud keys) are not passed on. A profile's `launch_env` may not set any `YGG_` variable. This filters the environment only; files and keychain items your OS user can read stay readable.

  The proxy variables (`HTTP_PROXY`, `HTTPS_PROXY` and their lower-case forms) pass to agents unchanged, so a proxy URL with a user name and password in it reaches every agent. Use a proxy that needs no credentials in its URL, or unset those variables before you start the conductor.

  `SSH_AUTH_SOCK` is passed so git over SSH works. It is the address of your running SSH agent: an agent can use every key loaded in it, to push or pull over SSH or to log in to any host those keys open, without seeing the keys themselves. If your SSH agent holds keys you don't want agents to use, run the conductor without `SSH_AUTH_SOCK` set, or from an OS account whose SSH keys and SSH agent hold only what the projects need. Unsetting it stops passing your SSH agent; SSH key files and any separately configured agent socket your OS user can read stay reachable. See [Known gaps](#known-gaps).

  A T3 session is different: it runs in the environment of the T3 server that starts it, and Yggdrasil only adds its identity and folder variables, so any credential in the T3 server's environment reaches the session unfiltered.
- **Withheld variables.** These never pass from your environment to an agent session: the test controls `YGG_TEST_MODE` and `YGG_NOW`; `YGG_SUPERVISOR_FOR`, which names a supervisor's own activation; the Codex-builder test settings `YGG_TEST_CODEX_VERSION`, `YGG_TEST_PLATFORM`, `YGG_TEST_RELAY_DELAY`, `YGG_TEST_RELAY_HOLD`, `YGG_TEST_ASSEMBLY_HOLD` and `YGG_TEST_RELAY_SEQ`; the relay's variables `YGG_RELAY`, `YGG_VIA_RELAY`, `YGG_RELAY_REQUEST` and `YGG_RELAY_SIGN_IN`; and the Linear credentials, `YGG_LINEAR_TOKEN` and every `LINEAR_*` variable. Yggdrasil sets `YGG_RELAY` itself for a Codex builder, to that builder's own relay folder. Other `YGG_` variables pass. The list applies to the variables an agent inherits. An entry in a profile's `launch_env` is passed as configured, a `LINEAR_*` name included, and `launch_env` may not set any `YGG_` variable.

## The guard hook

Every Claude Code session the conductor starts gets a settings file that registers Yggdrasil's guard hook for every tool call. The hook command is the absolute path of the `ygg` that was on the launching `PATH`, so a session can't swap in another `ygg` later, and the settings set `disableAllHooks` to `false`. If no `ygg` is on the launching `PATH`, or the hook can't be written, the launch is refused (exit code 3) and nothing starts.

Before each tool call the hook:

- denies T3's messaging tools and the `t3` command;
- denies shell commands that would push to anything other than `ygg/...` branches, force-push, delete branches or recursively delete files, rewrite history (`filter-branch`, `filter-repo`, `reset --hard`), or send data out (`curl` and similar with an upload or request flag, `scp`, `rsync`, `nc`, `sendmail` and similar);
- denies ways to skip the push check: `git push --no-verify`, overrides of `core.hooksPath`, `core.fsmonitor`, git aliases, include files or the worktree-config extension (through `-c`, `--config-env`, `GIT_CONFIG_*` variables or `git config` writes and section edits);
- denies direct ref writes: `git update-ref`, `git symbolic-ref` writes and `git replace`;
- treats as unresolved any git subcommand that isn't a git built-in, so aliases and `git-<name>` programs are refused whatever they would run, along with `--exec-path` and changes to `PATH` or `GIT_EXEC_PATH` in a command that runs git (`git filter-branch` and `git filter-repo` are refused as history rewrites);
- denies setting or unsetting `YGG_` variables, and shell constructs it can't resolve (`eval`, `source`, `xargs`, shells fed from stdin or a file, and similar), including text it won't try to read the way a shell would: carriage returns, line continuations, unusual whitespace, a `#` inside a word, and a comment in a command that also holds quotes or backslashes;
- lets senior users run only read-only git commands and no file edits;
- refuses every tool call while the session's programme, or everything, is paused or stopped, so running work halts at its next tool call;
- refuses every tool call when the session's node is unknown to the tracker, the tracker can't be read, or the hook's input is malformed;
- records a heartbeat, so the conductor can tell a working session from a dead one.

The hook inspects only `Bash` commands and T3 tools, by pattern. It does not inspect file edits, web fetches or other MCP tools, and it can't see what an interpreter or script does. Codex builders have no tool hook. Yggdrasil's git hooks run in their clone, and the receive step runs the lane checks again in the home, where the agent cannot reach. See [Known gaps](#known-gaps).

## What agents may do without asking

A Claude Code agent runs non-interactively, so a tool call that needs an approval is simply denied: nobody is there to give it. With its own settings folder (`agent_claude_config_dir`), an agent has nothing else that allows it anything, so it couldn't even read its tracker or run `ygg`. Yggdrasil therefore writes permission rules into each launch's settings file, but only after you agree, once, to one of two rule sets:

- **Standard** (the one most people want): run `ygg agents allow-standard`. It prints the exact rules for each role and records nothing. If you agree, run `ygg agents allow-standard --yes`.
- **Strict minimum:** run `ygg agents allow-minimal`. It records your agreement straight away.

Until you agree, nothing is granted, and a launch whose agent has its own settings folder is refused (exit 3) with both commands named. Owed work for such an agent shows in `ygg status` as `blocked`, with `agent-permissions` in `blocked_by` and the reason (and the command to run) in `held_reason`; it clears by itself once the agreement is valid. A launch that uses your own Claude Code setup is unchanged.

The commands are yours alone: they are refused (exit 3, `user-only`) in any agent session, that is with `YGG_NODE` or `YGG_ACTIVATION` set, and inside an agent's worktree, staging folder or scratch folder. Your agreement is recorded in `_ygg/agents-agreement.json` in the files tracker folder (`files_root`), whichever tracker you use, with mode 0600. It holds the rule set you agreed to, its version and the programmes it covers.

Agreement is per programme: agreeing covers every programme that exists at that moment. A launch in a programme created later is refused until you extend the agreement with `ygg agents allow-standard --yes --programme <name>` (or `ygg agents allow-minimal --programme <name>`); the refusal names that command.

An agreement file that is a symbolic link, or whose real location is inside an agent's worktree, staging folder or the scratch root, never counts, and the commands never write through a link. The agreement is read afresh at every launch, so an agreement or a revocation reaches a conductor that is already running at its next launch. No other place counts: `agent_permissions` in a config file or profile is an error, and in a programme, project plan or work item it is ignored. `ygg agents revoke` withdraws the agreement for every programme; sessions already running keep the settings they started with.

**Versions.** Each rule set has a version, raised whenever its rules allow more. When a newer Yggdrasil's rules are wider than the version you agreed to, launches are refused (exit 3) until you run the command again, see the new list and agree.

The minimal rules, for each launch:

- `defaultMode: dontAsk`: anything no rule allows is denied straight away.
- `Bash(ygg *)`: the agent's own `ygg` commands. `ygg` refuses the commands reserved for you. A rule never matches a compound command such as `ygg inbox && other`.
- `Read` of its project's folder in the tracker (its rehydration document, the brief and the records). A programme reviewer gets the folders of its programme's projects. Reads inside the agent's own working folder need no rule.
- For project managers, team leads and workers: `Edit` (which covers writing new files) inside its own worktree. For team leads and workers in a Git worktree, also `git add` and `git commit`; project managers get no git write rule.
- For reviewers: `Edit` of their own scratch folder only, where they write their verdict, and `git diff` and `git show` with arguments. Senior users edit nothing.

The standard rules add:

- For every role in a Git worktree, and for reviewers anywhere, read-only git, in a few exact shapes only: `git status [--short|--porcelain]`, `git diff [--cached|--stat|--name-only] [<rev>]`, `git log [--oneline] [-n N] [<rev>]`, `git show [--stat] <rev>`, `git rev-parse <rev>`, `git rev-parse --abbrev-ref HEAD` or `git rev-parse --show-toplevel` and `git branch --list [pattern]`. The rules allow `git status`, `git diff`, `log`, `show`, `rev-parse` and `branch --list`, with or without arguments; the guard hook then holds every git command that reads to those shapes.

  Each must be one simple command run from inside the agent's worktree, with no path, no other option, no `cd`, `pushd`, `env`, `export` or variable assignment, and no pipe, redirection, substitution or second command; a revision is one plain word that names no file. There, git selects the lane's own repository as the launch recorded it: the same git directory and common git directory, neither inside the lane itself (a nested or rewritten `.git`, or redirected lane metadata such as `commondir` or `HEAD`, is refused).

  Editing git's metadata with Claude Code's file tools is refused too: any `.git` component in any case, and any path that reaches a `.git` folder or the lane's recorded git directories (relative to the agent's folder, through symbolic links or a differently cased alias, compared by file identity). Anything else that reads with git (`git grep`, `blame`, `ls-files`, `cat-file`, `log -p`, `show <rev>:<path>` and so on) is refused with the list of shapes. `--output` and `--no-index` are denied in any position and abbreviation, and setting `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE` or another variable that points git elsewhere is denied in any command.
- For team leads, workers and senior users, the project's named test and build commands, with any arguments. The project manager lists them in the project plan's header, `agent_commands: [npm test, npm run build]`, and they count only as you approved that header with `ygg pid approve`: never from a config file, profile, programme record, a later edit of the plan or a work item. Each must be one plain command, with no shell operators, quotes, `$`, backticks, `*` or parentheses. A test command runs the project's code, so it can do whatever that code does.
- For team leads and workers in a Git worktree, `git mv`, `git rm` and `git restore`.
- For team leads in a Git worktree, exactly `git push origin ygg/<project>/lane/<team lead>`: its own lane branch, nothing else, and no other form of the command (not even with `-u`). The push check below still applies.

Paths are absolute and resolved through symlinks. A path that would read as a pattern (it holds `*`, `?`, `[`, `]`, `\`, `!`, parentheses or a line break) refuses the launch. The rules were checked against Claude Code 2.1.322 with a clean settings folder and an untrusted repository. With the minimal rules, the agent ran `ygg`, read its tracker and wrote in its worktree, and was denied writes, shell commands and reads elsewhere. With the standard rules, it ran read-only git, a named command and its own lane push, and was denied `git diff --output`, another lane's push and `git checkout`.

**Your project's own Claude Code settings.** By default an agent reads its project's instructions (`CLAUDE.md`) but not the project's settings (`.claude/settings.json` and `.claude/settings.local.json`, with their hooks and permission rules). Yggdrasil supplies the guard hook, the agreed rules and its own lane commit check instead. It starts Claude Code with `--setting-sources user`, adds the working folder back as a `CLAUDE.md` folder (`--add-dir` with `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1`), and keeps its own `--settings`. If you want agents to load the project's settings too, set `agent_project_settings: include` in your own config or profile; no other layer counts.

**Lane commits.** Every agent commit in a lane worktree passes Yggdrasil's own lane check (`ygg lane-check`, run by the lane hooks; see [Launchers](launchers.md#headless)):
- the staged content, the staged file names and the commit message must not match a term in the profile's `leak_denylist` or a common secret shape. The lane check reads only the profile's list, and leaves `YGG_LEAK_DENYLIST` and git config alone;
- no CI workflow may be touched (that is a hard stop) unless the project's approved plan allows workflow changes, no git hook file unless it allows hook changes, no file of an already accepted work package, and no credential file: `.env`, keys (`*.pem`, `*.key`, `*.p12`, `*.jks`, `id_rsa` and the like), the standard stores (`.aws/credentials`, `.git-credentials`, `.netrc`, `.pypirc`, `.kube/config`, the gcloud, gh and Terraform credential files), and `.npmrc`, `.yarnrc` or `.docker/config.json` when they carry authentication (npm and yarn keys in any quoting, with `=`, `:` or a space, registry-scoped or not; a Docker config is decoded with every key seen, duplicates included, keys compared with Unicode case folding as Docker does and any non-ASCII key counted, and is checked as raw text too; one that doesn't decode is refused). A path shaped like a secret is refused too, deleted or not, and is never repeated in the message;
- when `commit_identity` says `trailers: none`, the message may hold no `Co-Authored-By` trailer;
- no touched path name may hold a carriage return. Such a commit is refused with `<path>: a path name holding a carriage return can't be checked; rename it`, where the name shows a carriage return as `\r` and a line break as `\n`, and a name shaped like a secret stays masked. The push check and the receive step refuse the same names (see [The push check](#the-push-check)). Renaming such a file inside a lane is refused too, because the old name still holds the carriage return, so rename it outside the lane checks, for example yourself in the home. A name holding only a line break works as before;
- no commit at all while a work package of the lane is being checked, and the lane branch may not move to a commit that drops its newest accepted commit (an amend, reset or rebase).

The home repository's own git hooks do not run on lane commits. Its pre-commit runs once, in the merge check before the merge into main (see [CLI reference](cli-reference.md#git)). The guard hook refuses `git commit --no-verify`, `-n` and any short-flag cluster holding `n`, and the push check runs the same lane check on every pushed commit except main's own commits that a lane sync brought in, so a commit made with its hooks skipped (by a script, say) still can't reach the remote.

**T3 sessions.** The agreement is checked the same way before a launch, whichever route it takes, and a T3 session gets the same agreed rules in the `.claude/settings.json` T3 loads from its worktree, beside the guard hook, plus one rule to read its own private prompt file (`state/launch/<activation>/prompt.md`), which T3 points it at. Without a valid agreement a T3 launch is refused, and its owed work shows the permissions hold in `ygg status`. The exception is a launch with no agent Claude folder configured (`agent_claude_config_dir` empty): it needs no agreement, because the T3 session then runs under your own Claude settings and not under rules Yggdrasil writes.

**Codex.** For Codex the equivalent is its sandbox: `codex exec` never asks for approval, and Yggdrasil chooses the sandbox for each role. A Codex team lead or worker gets `workspace-write` rooted in its lane's box, with the clone one level down; a PM or an idle senior user gets an empty scratch folder; a testing senior user gets a fresh test clone. A Codex reviewer gets `workspace-write` rooted in an empty scratch folder, where it writes its verdict, and no write access to the state or tracker folders, so its checkout stays read-only. Each also gets its relay request folder and nothing else: the command line sets no extra writable folders, no network, and no write access to `/tmp` or to your temporary folder, whatever your own Codex configuration says.

Every Codex session runs with a Codex home Yggdrasil writes, holding only some settings of your model provider and, for an eligible session, links to Yggdrasil's one shared login, so your MCP servers, hooks, rules, skills and approval settings never reach an agent (which provider settings are copied is under [Agent environment](configuration.md#agent-environment)). The Codex home is outside every Codex sandbox's writable folders, and the sandbox checks a write where a link leads, so a Codex agent cannot write or replace the shared login through its links. Codex's own process holds the sign-in keys, and Yggdrasil's config tells Codex to leave all of them out of the commands it runs for the agent (`shell_environment_policy`).

**Who gets the shared login.** Shared login links go only to an eligible session: one on Codex's default provider, on the supported platform and version (codex-cli 0.170.0 on macOS), with an eligible login folder (see `agent_codex_login_dir` in [Configuration](configuration.md#profile-keys)). A session whose Codex config names a model provider with its own `base_url` gets no shared login and none of `CODEX_API_KEY`, `OPENAI_API_KEY` or `CODEX_ACCESS_TOKEN`, except those the provider itself names as its `env_key` or in its `env_http_headers`; Yggdrasil removes the others after every overlay. A variable the provider names reaches the session only through the ordinary allowlist, `agent_env_passthrough` or an approved `launch_env` overlay.

A Codex agent's `ygg` calls go through a relay: the supervisor runs each one outside the sandbox with the agent's own identity, and each command's own identity and role checks apply as they do for a Claude agent of the same node. The relay carries a fixed list of commands, and nine that a Claude agent may run are not on it: a Codex builder cannot run `pause`, `backlog`, `northstar`, `plugins`, `profile`, `standard`, `digest`, `morning-go` or `dashboard` (see [CLI reference](cli-reference.md)). While its programme is paused or its node is stopped, the relay refuses its new calls with the same messages the guard hook gives. Under pause a call already being served finishes; a stop cancels it and reports it as stopping, with its outcome unknown.

For a lane's box, Yggdrasil's own code outside the sandbox does not read, write or run git on the files inside it. It opens the box folder itself only by descriptor, to check that it is the recorded box and to start processes in it, and every read or change of the clone runs in a sandboxed helper with the agent's own rights. That helper is started by the Codex CLI's `codex sandbox` command, which itself runs outside the sandbox, with your rights and with the box as its working folder, for the steps that prepare a box at launch, report on it, and pack or take in its commits.

Yggdrasil gives the helper a Codex home of fixed settings and no login, which turns off the same Codex features as a builder's own config. The re-probe's row P-14 checks one setting: a helper step started in a box whose project config sets `sandbox_mode = "danger-full-access"` still cannot write outside the box. No other project setting is probed.

Test clones and scratch folders are handled differently: once their session has ended, Yggdrasil removes them, without following links. A test clone it cannot remove is held and shown by `ygg status`; a scratch folder, or a relay folder, that an agent made unreadable is left under the state root's `scratch/_removing/` or `relay/_removing/` folder, without a status line, for you to delete.

The reviewer's Codex settings are checked on codex-cli 0.170.0 only. Reads and commands are not narrowed: a Codex agent may read any file and run any command its OS user may, inside that sandbox. No agreement is asked for Codex sessions in this build, because neither rule set changes what they may do, and Codex has no project-settings switch here.

## Hard stops

These actions are meant to wait for you, inside or outside an envelope: pushing anywhere outside the project's `ygg/...` branches, force-pushing, deleting branches or data, rewriting history, sending anything outside, changing CI workflows, and spending money. The guard hook and the push check refuse the shell forms listed above. A decision whose `--action` names a hard stop can never become provisional. Spending can never be granted, even as a standing permission. Nothing detects spending by itself.

## The push check

Every agent worktree has git's hooks folder pointed at Yggdrasil's pre-push script, which runs `ygg push-guard` with git's remote name and URL. For each pushed ref it:

- allows only fast-forward pushes of `ygg/<project>/lane/<node>` or `ygg/<project>/_integration` branches, for a project whose approved plan names that repository;
- requires the destination URL to be one the repository had when you approved the plan (git's own URL rewrites applied, local paths compared as absolute paths). A check without a URL when a remote was recorded, a relative URL, or any URL when the repository had no remote at approval, is refused;
- binds the branch to the caller: a team lead may push only its own lane, a worker its team lead's lane, a project manager only the integration branch; senior users and reviewers may not push;
- refuses deletions, tags, non-fast-forward pushes and branches of other projects;
- refuses the push when any commit being sent touches `.github/workflows/`, even if a later commit undoes it, unless the plan allows workflow changes. Main's own commits that a recorded `ygg lane sync` brought into the lane do not count, as long as your home's main still holds that sync's main;
- ignores `GIT_DIR`-style variables and git replace refs, so it reads the real repository and commits.

**Carriage returns in a range.** The push check and the receive step refuse a path name holding a carriage return in every commit of the range they check. On a lane that hasn't synced, that range also holds the commits main gained after the plan's approval that the lane started from. A carriage-return name added to main in that time therefore makes the lane's pushes and receives refuse, though the lane never touched the file. A recorded `ygg lane sync` takes those commits of main out of the range, as long as your home's main still holds them.

**A recorded lane sync.** The push check also checks that a recorded sync merge holds only the merge of its two sides. Inside an agent's sandbox (`ygg lane-check`, an agent's own `ygg push-guard`, the lane hooks and relayed calls) this check writes nothing. It reads git's listings of the sync, its two parents and their merge base, and starts no file merge, so no merge driver runs. Each path in the sync must hold the value both parents agree on, the value of the side that changed it, or the base's value. A sync it can't verify that way is refused there with `<commit>: this sync can't be checked inside the sandbox (<condition>); it is checked again when the work is received`. A path shaped like a secret shows as `(a path shaped like a secret)`.

The conditions it can't verify inside the sandbox:
- a path changed differently on both sides (the same change on both sides passes);
- a path added on both sides;
- a path deleted or renamed on one side and changed on the other;
- a link, a submodule or a file mode changed on both sides;
- a criss-cross merge base (the parents have more than one), or no merge base at all;
- a path that git lists twice;
- a changed path name that isn't UTF-8.

This has a cost. An honest sync where both sides edited the same file is refused inside the sandbox even when git merges it cleanly, and so are criss-cross syncs and a rename or delete on one side with an edit on the other. These are settled when the work is received: `ygg wp ready`, `ygg merge lane` and the receive step merge the sync again outside the sandbox, in a private temporary object folder, and pass it when the result matches. A sync whose merge conflicts there is refused.

The pre-push script runs only if git runs hooks. `--no-verify` and hooks-path overrides are refused by the guard hook, but an agent that reaches git another way (an interpreter, or a Codex session) can skip it. For a Codex lane, the receive step runs every lane check again in the home before the lane moves. It also refuses a Codex lane's commit that adds, changes or removes a `.lfsconfig` file, in any folder and whatever the letter case of its name.

## Git settings in your repositories

Git config can name programs for git to run: merge drivers, filters, diff tools, signing programs, editors, pagers, SSH commands, credential helpers and transports. Yggdrasil's own git calls (creating worktrees, merging lanes, reading history) never run any of them.

- Every git call Yggdrasil makes itself forces the program settings off (hooks, fsmonitor, signing, editors, pager, SSH command, askpass, credential helper) and allows no network transport. It ignores your system git config and your own global config, apart from your name and email, and drops `GIT_DIR`-style, `GIT_CONFIG*`, `GIT_EXEC_PATH` and program variables from its environment.
- Before it creates, reuses or checks out a worktree, or merges in a repository, Yggdrasil reads every config value its own git would load there, in the repository and worktree scopes, with includes followed. Its own git calls never load your global or system git config: they skip the system file and replace your global file with a minimal one of Yggdrasil's, so helpers configured there never run in them. An agent's own git does use your real global and system config, and this check does not read them; see [Known gaps](#known-gaps). If any key is not on the list below, the launch or merge is refused (exit code 3) and the message names the repository and the key. Includes are refused too. A config git can't read counts as refused, and git older than 2.26 is refused because it can't report scopes.
- New worktrees are created without a checkout, checked against the list, then filled in. A worktree whose creation was interrupted is filled the same way, and refused where filling it would overwrite a file someone put there.

The keys a repository may set:

| Area | Keys |
|---|---|
| Identity | `user.name`, `user.email` |
| Repository format | `core.bare`, `core.repositoryformatversion`, `core.filemode`, `core.ignorecase`, `core.precomposeunicode`, `core.logallrefupdates`, `extensions.worktreeconfig`, `extensions.objectformat` (`sha1` or `sha256` only), `lfs.repositoryformatversion` |
| Line endings and whitespace | `core.autocrlf`, `core.eol`, `core.safecrlf`, `core.whitespace` |
| Remotes and branches | `remote.<name>.url`, `remote.<name>.pushurl`, `remote.<name>.fetch`, `branch.<name>.remote`, `branch.<name>.merge`, `fetch.prune`, `push.default` |
| Pull and merge behaviour | `pull.rebase`, `pull.ff`, `merge.ff`, `init.defaultbranch` |
| Display | `color.*` |
| Submodules | `submodule.<name>.url`, `submodule.<name>.path`, `submodule.<name>.branch` (never `submodule.<name>.update`) |
| Aliases | `alias.*`, unless the value starts with `!` (a shell command) |
| Git LFS | `filter.lfs.clean`, `filter.lfs.smudge`, `filter.lfs.process` and `filter.lfs.required`, with the standard Git LFS values only |
| Overridden | `core.hookspath` and `core.fsmonitor` (Yggdrasil's calls force both off) |
| Yggdrasil | `ygg.*` |

Anything else, such as a merge driver, a filter, `diff.external`, `core.sshCommand`, `gpg.program` or `include.path`, refuses the operation. Remove the setting or move the repository's work elsewhere. This covers Yggdrasil's own git calls only. An agent running git in its worktree uses git as you have it configured, except that the guard hook refuses aliases (see [The guard hook](#the-guard-hook)).

## Main is protected by the server

Yggdrasil keeps agents off your main branch by convention, and GitHub enforces it:

- Only you merge into main. `ygg merge main` is reserved for you, so no agent session can run it, and it merges into your local main only after the merge check passed for the current main and integration heads. With `--print` it changes nothing and gives you the git command or the pull request to make. `merge_mode` doesn't change this in this release. Pushing main is a hard stop.
- `ygg pid approve` checks branch protection on `main` for every repository the plan names, using `gh` with your login. By default (`branch_protection: refuse`) it refuses approval unless the policy binds administrators, disables force pushes and deletions, and requires at least one approving review. Either kind of GitHub protection counts: classic branch protection, or active repository rulesets that nobody may bypass and that together block force pushes and deletion and require an approving review. `warn` approves and raises an alert; `off` still asks GitHub but ignores a missing or unsafe policy. The check runs once, at approval.
- Local commits and merges an agent makes in your home checkout with plain git are not blocked by the guard hook. Server-side protection on GitHub is what keeps them out of your remote main.

CI on `ygg/*` branches should run with read-only permissions and no secrets, with any job that needs secrets behind a GitHub environment that requires a reviewer.

## Secrets

- Strings that start like known tokens are replaced with `[REDACTED]` in messages and in most tracker records Yggdrasil writes. The prefixes are: Linear `lin_api_` and `lin_oauth_`; Anthropic `sk-ant-`; OpenAI `sk-proj-`, `sk-svcacct-` and `sk-admin-`; GitHub `ghp_`, `gho_`, `ghs_`, `ghu_`, `ghr_` and `github_pat_`; AWS access key ids (`AKIA` or `ASIA` followed by 16 capital letters or digits); and Slack `xoxa-`, `xoxb-`, `xoxp-`, `xoxo-`, `xoxs-` and `xoxr-`.

  Redaction also covers a refresh token value of 20 or more characters in its JSON, YAML, env and log forms, and only the value is replaced. It follows a `refresh_token` name in one of four forms, each in any letter case:

  - unquoted, followed by `:` or `=` with optional spaces or tabs: `refresh_token: <value>`, `REFRESH_TOKEN=<value>`, `refresh_token=<value>`;
  - double-quoted, followed by `:` with any whitespace, line breaks included: `"refresh_token": <value>`;
  - escaped: `\"refresh_token\": <value>`;
  - single-quoted, followed by `:`: `'refresh_token': <value>`.

  The value is double-quoted (`"<value>"`), single-quoted (`'<value>'`, which can't hold `"`), escaped (`\"<value>\"`) or unquoted.

  Some forms are left out and are not redacted: the names `refreshToken` and `refresh-token`, a quoted name followed by `=`, and a value shorter than 20 characters. An unquoted name has no boundary on its left, so a longer name that ends in it, such as `my_refresh_token=<value>`, is redacted too. This errs toward hiding.

  A quoted value after a `refresh_token` name is hidden as a whole, from its opening quote to the matching closing quote, line breaks included. A double-quoted value ends at the next `"`. A single-quoted value ends at the next `'` and holds no `"`. An escaped value, opened by `\"`, ends at the next `\"`. The length counts the literal characters between the quotes, so a backslash and the character after it count as two, and 20 or more is hidden. Each message body, stored string and command output is redacted on its own, so a quote in one record never reaches into the next.

  When a quoted value has no closing quote in that text, the unquoted rule applies from just after the opening quote, so an unclosed escaped value of 20 or more characters is hidden. An unquoted value ends at whitespace, a quote, an escaped quote `\"`, `&`, `,`, `;`, or an escaped line break (`\n` or `\r`), so an unquoted value of 19 characters followed by `\"` is kept.

  A later apostrophe can close an earlier single quote that was left open, and the rule then errs toward hiding. In this text the apostrophe in `Alice's` closes the value, which is the 20 characters `short`, the line break and `message: Alice`:

  ```
  refresh_token='short
  message: Alice's reminder, and more words after it
  ```

  The output reads `refresh_token='[REDACTED]'s reminder, and more words after it`.

  Redaction covers the other shapes a copied Codex login holds too: JSON Web Tokens (`eyJ` followed by two dot-separated parts of at least 10 letters, digits, `-` or `_` each) and older OpenAI keys (`sk-` followed by at least 32 letters, digits, `-` or `_`). That `sk-` rule errs toward hiding, so a long hyphenated name that matches it, such as a file or branch name, is hidden too.

  The lane check refuses an agent's commit that holds any of the prefixed shapes. For the three shapes of a Codex login it is narrower, and refuses only a string the commit adds to a file, naming the file and line and never the string: `<path>: line <n> adds a token-shaped string (a JSON Web Token, an sk- key or a refresh_token); remove it`. For a refresh token the lane check refuses only the lowercase JSON form, `"refresh_token": "<value>"`, and its escaped form `\"refresh_token\": \"<value>\"`, and for an `sk-` key only one of letters and digits; the other forms are redacted and pass the lane check.

  A token-shaped string already present anywhere in the repository at a parent of the commit passes, so moving, renaming or reformatting a file that holds one is not refused; for a `refresh_token`, only its value counts, so the spacing around it does not matter. A token longer than 64 KiB is never searched for in a parent's tree, so it is treated as newly added and refused. A commit of a copied `auth.json` is refused.

  To commit a sample token, for a test or an example, build it from parts at run time, for example `"sk-" + "ant-" + "x" * 24`, so no token-shaped literal is ever in a file or a diff (see [Contributing](contributing.md#keeping-secrets-and-personal-data-out)).

  Other token formats, secrets with no recognisable prefix, and credentials embedded in a URL (such as `https://user:password@proxy.example.com`) are not caught. On a Claude Code worktree lane, after a lane sync, the push check does not judge main's commits again, for tokens or for workflow changes (see [The push check](#the-push-check)). Review the output of `ygg profile show` and `ygg config explain` before you share it. Treat all of this as a safety net that can miss things.
- `ygg profile show` hides the whole value, containers included, under a key that looks secret. A key name looks secret when it contains `secret`, `token`, `password`, `passwd`, `credential`, `api_key`, `apikey` or `private_key` in any case (so `tokens` and `client_secrets` are hidden), or when a part of it, split on `_`, `-` and `.`, is exactly `key`, `auth`, `authorization`, `cookie`, `session`, `bearer`, `signature` or `pat` in any case (`STRIPE_KEY`, `AUTH_HEADER`, `SESSION_COOKIE`). One name with a secret-looking part holds a short team prefix and is shown as it is: `linear_team_key`. `linear_token_store` and `linear_token_file` hold a store choice and a path, but their names contain `token`, so `ygg profile show` hides them; only `ygg config explain` shows those two as they are.
- Agents can read any file your OS user can read, including credential files and keychain items your user can open without a prompt.
- Yggdrasil's own Codex login is one folder for your user (`agent_codex_login_dir`, by default `~/.config/yggdrasil/agent-codex`, mode 0700), and its `auth.json` is the one login every eligible Codex session shares. Links to it reach only an eligible session on Codex's default provider, on macOS with codex-cli 0.170.0, the pair Yggdrasil has probed. `CODEX_API_KEY` reaches such a session too. On a model provider with its own `base_url`, a Codex session on any platform or Codex version gets `CODEX_API_KEY` exactly when that provider names it as its `env_key` or in its `env_http_headers` (see **Who gets the shared login** under [What agents may do without asking](#what-agents-may-do-without-asking)). A project reviewer on Codex's default provider, on another platform or Codex version, gets neither the links nor the key and needs a model provider with its own key.

  While an eligible Codex session runs, its Codex home holds `auth.json` and `auth.lock` as links to that folder, and Yggdrasil removes the links, without following them, once the session has ended. Every agent session can read the shared login, Codex and Claude Code alike, as it could read your own `~/.codex/auth.json` before. Claude Code agents run with no OS sandbox, so they can also replace or delete it. If that matters to you, sign Codex agents in with an API key that has a spending limit.
- Each Codex launch keeps its Codex home, `<state root>/launch/<activation>/codex-home/` (a 0700 folder). Its `config.toml` (mode 0600) holds a copy of your provider's settings, which may carry a credential: a literal header or query parameter, or a user name and password in the address. Keep a provider key in a variable the provider's `env_key` names, so it is not copied. Codex writes its own files there too, such as session logs, which may hold anything the agent read or printed.

  Every headless agent's output is kept as well, Claude Code and Codex alike, in `<state root>/output/<activation>/stdout.log` and `stderr.log` (mode 0600). A Codex builder's relay keeps every request it ran, with the text of any file the agent handed in, and every answer, unredacted, under `<state root>/output/<activation>/relay/`. These files may hold anything the agent read or printed, a token included. Nothing removes them when the session ends; they stay for the life of the state folder.

  Leave the `codex-home` folders, the `stdout.log` and `stderr.log` files and the `relay` folders out of backups and bug reports. Once no agent session is running, you may delete the `codex-home` folder in any activation's launch folder, and the `stdout.log`, `stderr.log` and `relay` folder in any activation's output folder; a new launch writes fresh copies.

  A Codex agent can read the shared login through its session's link, and nothing stops it passing that text through a relayed `ygg` call into tracker records or writing it into a verdict, where only the shapes listed above are hidden, and a token the agent has reshaped is not caught.

  New boxes get the home's approved remote URL without credentials: Yggdrasil drops the password from the address, and for `http` and `https` the user name too, before it writes a box's `.git/config`. Boxes made before v1.1.2 may still hold a credentialed address, in every live, test and quarantined box. Check one from a folder outside the box with `git config --file <box>/checkout/.git/config remote.origin.url`, which reads only that file. Never share a box or a copy of one in a bug report.

  An approval made by an older version held the same credentialed address until v1.1.2 rewrote it. Treat a credential you find in an old box or an old approval as exposed to agents: revoke it and replace it with a new one. The rewrite changes only the current approval file, so earlier copies may remain, for example in quarantined boxes, agents' output logs, the tracker's history and your backups.

## Stopping things

Stops and pauses are recorded on your machine before anything else, in Yggdrasil's safety folder. By default that folder sits next to the state folder (`~/.local/state/yggdrasil.safety`). It is kept apart from the state folder on purpose: wiping or losing the state folder doesn't lift a stop or a pause.

- `ygg pause` pauses everything and `ygg pause <programme>` pauses one programme. Pause writes a marker in the safety folder, then records the pause in the tracker. If the tracker can't be written, pause exits 8, but the pause already holds. While paused, nothing launches, and Claude Code sessions halt at their next tool call. A running Codex builder keeps working in its box until it ends, and the relay refuses every `ygg` call it makes while the pause holds (a call already being served finishes), so it cannot record, hand in or receive work. Use `ygg stop` to end a Codex builder now. You and any Claude Code session may pause; a Codex builder cannot, because its relay does not carry `pause`. Only you may resume.
- `ygg stop [<programme>|<node>]` is the emergency stop. It works in this order:
  1. It writes a stop marker in the safety folder, so nothing new starts in the scope, and a Codex builder's relay refuses its `ygg` calls from then on (a call it was already running is cancelled and reported as stopping, with its outcome unknown).
  2. It finds the running headless agents in scope from the local launch records and a check of your processes. It doesn't need the tracker for this.
  3. It signals each headless agent's process group, Claude Code and Codex alike, and kills it after a short grace period (`stop_grace_seconds`, default 10): first an interrupt, then a termination signal after the grace period, then a kill after another. T3 sessions are not signalled: the stop marker makes the guard hook deny a stopped T3 session's next tool call, and nothing more is sent to its thread. A reply the session is already writing can finish.
  4. It records the stop in the tracker, waiting at most 5 seconds for it. If the write fails it exits 8 with `stopped <n> session(s); tracker write failed`; if the tracker stays busy it exits 8 with `... tracker write pending`.

  Stop only signals a process it can identify as that agent (its recorded start time, or the agent's own environment). A live process it can't identify is listed in the message and left alone, and stop exits 7. A process an agent detached from its own process group can survive. Nothing in the scope starts again until you resume.
- A session stopped by `ygg stop` gives back the work it was given, so after `ygg resume` that work is offered again. A session that exited normally once a stop had begun signalling it (Claude Code exits cleanly on the signal) may have finished or been cut short, so it is held until you settle it. Only a signal the system could not send at all (the process was already gone) leaves a normal exit counted as done.

  A held session raises one `ygg-stop-held` alert, shows its node as blocked by `uncertain-activation` with the activation in `uncertain_keys`, and keeps the node from launching. `ygg launch` is refused too (exit 3) while the held session was given any work, because the agent would see that work again; it goes ahead only when the held session was given nothing. Settle it with `ygg node release <node> --as aborted` to offer its work again, or `--as failed` to treat it as done.
- `ygg resume [<programme>]` lifts exactly the stops and pauses that exist when it runs: it records their ids in the tracker first, then removes their markers. A stop or pause made after that, even one made while the tracker was down, stays in force.
- A malformed config or profile file (not valid YAML or not a mapping) makes every command that acts on a project refuse, `ygg stop`, `pause` and `resume` included. With a malformed file Yggdrasil can't know which folders or which tracker it would act on, and acting on the defaults could report a stop or a resume that never reached the real project. Fix the file first; the message names the file and, for a YAML syntax error, the line. A file that exists but can't be read at all (for example because of its permissions) is refused the same way, and the message names the file.
- If something was interrupted, the next `ygg conductor tick` or `ygg rehydrate` finishes it: it signals any agent a stop didn't reach, records stops and pauses that couldn't be written to the tracker when they were made, and removes the markers of a resume that was recorded but didn't finish. A stop or pause recorded in the tracker but missing its marker still holds until you resume.
- `CLAUDE_PLATFORM_ENABLED=0`, a `pause` file in the folder named by `YGG_PLATFORM_STATE`, or a `pause` file in the folder named by the profile key `platform_pause_dir` stops all launches.

## Known gaps

These are accepted for this version and stated plainly. Each one can be used by a confused agent by accident, or by any agent that follows planted instructions.

- **Same OS user.** Agents run as you. They can read your files, credentials and keychain items your user can open, and edit Yggdrasil's own state and tracker folders directly. Editing those files can forge approvals, identities or node registrations, because nothing signs them.
- **Your global and system git config reach agents' own git.** The helper check reads only the repository and worktree scopes. An agent's git loads your `~/.gitconfig` and the system config, so a credential helper, filter or alias defined there runs when the agent's git uses it. Keep those files free of helpers you don't want agents to run, or run the conductor from an OS account whose git config holds only what the projects need.
- **Your SSH agent reaches headless agents.** `SSH_AUTH_SOCK` is on the agent environment's allowlist, so a headless agent can ask your running SSH agent to sign with any key loaded in it: to push or fetch over SSH, or to log in to another host. The agreed permission rules keep a Claude Code agent from running `ssh` itself, and the push check covers `git push` through git's hooks, but the project's test and build commands, and any script they run, can use the keys freely, as can a T3 session whose server has `SSH_AUTH_SOCK` set. The guard hook doesn't refuse `ssh`; it refuses `scp`, `sftp` and `rsync` as outbound transfers. Keep keys you don't want agents to use out of the SSH agent the conductor sees, or unset `SSH_AUTH_SOCK` before you start the conductor.
- **Dropping the markers.** A session that unsets both `YGG_NODE` and `YGG_ACTIVATION` is treated as you. The guard hook refuses `unset` and `env -u` of `YGG_` variables, but an interpreter or a script can start a process without them.
- **Interpreters and scripts.** The guard hook reads shell command lines. `python -c`, `node -e`, a script file or any other program can push, delete, send data or call `ygg` without matching a pattern.
- **Direct file writes.** The guard hook doesn't check file edits, except that senior users may not edit. With agent permissions agreed, Claude Code itself denies Edit and Write outside the agent's worktree; without them, an agent using your own Claude Code setup can edit any file that setup allows. A script or interpreter can write any file its OS user can write, including git configuration and Yggdrasil's state.
- **Your repository's Claude Code settings can reach agents.** An agent's worktree holds your repository's `.claude/settings.json` and `CLAUDE.md`. Every agent reads `CLAUDE.md`. A headless agent loads the settings file, and so runs its hooks, only when you set `agent_project_settings: include`; Claude Code then ignores that file's allow rules in a workspace you haven't trusted, but still runs its hooks. A T3 launch is refused when the repository tracks its own `.claude/settings.json`, and T3 sessions have their own settings gap (below).
- **Tools other than Bash.** Web fetches and MCP servers configured in your own AI tool (mail, chat, GitHub and others) are not inspected. Outbound checks cover selected shell command patterns only; for example `gh api` writes and `gh pr create` are not in the list.
- **No spend cap.** Nothing limits model spending or tokens. The number of sessions running at once is unlimited unless you set `max_concurrent_sessions`. The other controls are host load, the per-tick launch pacing and the per-node retry limit. Every wake starts a paid session on your login or key.
- **Your main session holds your authority.** The main session is an AI session that runs the reserved commands for you. It acts on your answers because its instructions say so, and no check enforces that.
- **Approval records are unsigned.** `actor: user` is a field any writer of a tracker file can set. The allowlist only constrains records written through `ygg`.
- **Provisional decisions rest on the agent's word.** Inside an envelope, whether a decision is reversible and fits the North Star are flags the agent sets when it raises the decision, and there is no North Star to check against in this build. A decision about pushing, deleting or spending that leaves out `--action` is not recognised as a hard stop.
- **Tracker credentials are readable by any of your processes.** The Linear token file and the macOS Keychain item can be read by anything running as your OS user, an agent included. The guard hook refuses the obvious paths (the token file, its folder, the `security` command, the keychain service's name), but a script can still reach them. A credential broker is planned for a later release.
- **The managed-worktree marker depends on the working folder.** A command counts as a managed session inside a folder holding `.ygg-managed`, so a session that drops its identity variables there is refused user-only verbs and its tool calls are denied. A process started in another folder is not covered.
- **`.claude` and `.ygg-managed` are agent-writable.** The guard hook refuses edits to them through file tools and plain shell words, but a script can still change them. Nothing prevents tampering with a T3 worktree's settings; it is detected before the next message.
- **T3 sessions can edit their own guard settings.** T3 takes the guard hook from the worktree's `.claude/settings.json`, a file the session itself can write; T3 has no settings path outside the worktree. Yggdrasil writes the file with `disableAllHooks: false` and, before every message it sends to a T3 thread, checks that the file is unchanged and that the worktree's `.claude` folder holds nothing else (in any letter case), so no `settings.local.json` or other override can apply. A repository that ships its own `.claude` files cannot run T3 sessions. A changed worktree marks the node stopped and raises `ygg-t3-settings-tampered`. Between two checks, a session that rewrites the file can run tools without the hook.
- **Codex sessions have no guard hook.** Codex builders are held by their sandbox, the relay and the receive step instead. Pause and stop make the relay refuse a Codex builder's `ygg` calls, but pause does not halt the builder itself: it keeps working in its box until it ends, so use `ygg stop` to end it.

  What stays open: the Codex CLI's `codex sandbox` command starts each helper step outside the sandbox with the box as its working folder, and re-probe row P-14 proves, on macOS with codex-cli 0.170.0 only, that a helper ignores one project setting an agent left in the box, `sandbox_mode = "danger-full-access"`. Other project settings are not probed. A background process an agent started can outlive the orphan scan and keep changing its own old box, by path and through files it holds open, until it exits, though never the next box, the home or anything outside its box.

  Lane code runs outside any sandbox at the merge check, after review and acceptance; the sandbox boundary is proved on macOS only; and every file in a box, live or quarantined, was writable by the agent (see [Quarantined boxes](#quarantined-boxes)).
- **An existing lane ref in a worktree lane is not content-scanned when it moves.** The reference-transaction check runs the lane check over the commits a lane-branch move adds in a Codex clone, and over the commits of a new lane ref in a Claude Code worktree lane. When an existing lane ref in a worktree lane moves, the hook checks that the lane keeps its accepted commits and its dropped-work history, and the commits the move adds go unscanned by this hook. This predates v1.1.2 and is tracked for a later release.
- **The shared Codex login is one file every agent can reach.** Every agent session can read Yggdrasil's own Codex login, and a Claude Code agent can replace or delete it (see [Secrets](#secrets)). A Codex agent cannot write it through its links, and the keys Codex holds are left out of the commands it runs for the agent, but it can read the login and try to commit it, pass it through a relayed `ygg` call or write it into a verdict. The lane check refuses JSON Web Tokens, `sk-` keys of letters and digits and the lowercase JSON form of a `refresh_token`, escaped or not. Redaction also covers the other forms of a refresh token listed under [Secrets](#secrets) and `sk-` keys holding `-` or `_`. A token the agent has reshaped can get past both.

  Two Codex sessions that refresh a ChatGPT sign-in at the same moment both send the same refresh token; Codex keeps one result, and the other session relies on OpenAI accepting that token again for about an hour, which is not documented; a session that still fails is recovered by launching it again. Logging in to a different account while sessions run makes the running sessions of the old account fail at their next refresh.
- **`ygg codex logout` is held back only by running sessions it can see.** Each Codex session's supervisor holds a shared lock on the login folder until Codex exits, and a logout refuses while anyone holds it. A Codex process that outlived its session holds no lock and can still write a refreshed login back after a logout; the commands an agent runs inside its sandbox cannot write the login folder.

  If a supervisor dies while its Codex still runs, the lock goes with it and a logout can end that session's sign-in; crash recovery that adopts the agent takes the lock again. A launch that has made its links but not yet taken the lock when a logout runs starts with no sign-in, fails inside Codex and is reported like a missing sign-in. A Codex agent can read the lock file and hold the lock itself, which only makes a logout refuse.
- **A missing Codex sign-in is reported, and the session still starts.** A Codex session with no sign-in starts and fails inside Codex. Before it starts, Yggdrasil raises one log-class `ygg-codex-sign-in` alert (listed by `ygg alerts` and kept out of what is delivered to you) naming the next step, again only when the next step changes, and `ygg status` shows `codex sign-in: none (<next step>)` until a Codex session starts with a sign-in.
- **Workers started through Claude Code's Agent tool share their team lead's session.** Their identity rests on the prompt.
- **A hook that doesn't run doesn't block.** If Claude Code can't start the hook process or the hook times out, Claude Code may run the tool anyway. A hook that runs and fails internally denies the call.
- **Your repository's own git hooks don't run in agent worktrees.** Yggdrasil points each agent worktree's hooks folder at its own lane hooks, so your pre-commit checks don't run on agent commits. They run once, in the merge check, before the merge into main.
- **Relays across domains are detected by reference only.** A message that passes `--relay-of` is checked. A message that quotes another domain's text without it is not detected, and the main session restating material from one domain to another is held back by its instructions only.
- **Configuration can run code.** Selecting a tracker, launcher or alert-forwarder plugin, and `plugin_paths`, make `ygg` import Python code. In your own shell, `ygg` reads `./yggdrasil.yaml` from the folder you run it in, so run it only in folders you trust, or set `YGG_CONFIG`.
- **The main session's lock is cooperative.** Only `ygg attach` and `ygg detach` read it; the reserved commands don't, so two sessions running as you could both act. The skill renews the lock before each reserved command.
- **Agents can't run these git extensions.** `git submodule`, `git lfs` and `git mergetool` are not git built-ins, so the guard hook refuses them along with aliases and other `git-<name>` programs. Run them yourself where a repository needs them.
- **Branch protection is checked once.** It is read at plan approval through `gh`; a later change on GitHub is not noticed.

### Quarantined boxes

A Codex lane's clone lives in a box folder, `<home>/.ygg-worktrees/<project>/lane/<team lead>.g<six digits>`. Yggdrasil quarantines the box when the lane is cleaned up after its merge, when a package on it is cancelled, when the clone is odd (a link, FIFO or other special file in its git folder, a dependency on something outside the box, a changed repository format, a missing or moved given commit, or a check that ran out of time), or when Yggdrasil was interrupted while it made or quarantined one.

Nothing is moved: the box stays exactly where it is, beside the live one, and nothing in it is renamed, edited or removed. The next clone is built at a new path. Yggdrasil never deletes a lane's box, and never reads, feeds or receives from a quarantined one again. (A testing senior user's test clone is not a lane's box: it is removed once that session ends.) Commits that `ygg wp ready` had not received, uncommitted changes and ignored files are only there.

`ygg status` lists, for each Codex lane, its live box first, marked `live; do not remove`, then each quarantined box, newest first, marked `quarantined <date>`, with the reason and what a report run inside the box saw. Every quarantined box is shown as one that may hold work that was not received. The counts and the metadata list are only what the report saw, and they can't prove that a box is empty, because the agent wrote every file in it. A box that depends on something outside it (an alternates file, a link or another pointer the agent made) is quarantined in place too, keeps working because it has not moved, and is shown with the paths it depends on.

To take work out of a quarantined box, follow the steps below. A box is untrusted, and so is any copy of one. A copy keeps the box's symbolic links, FIFOs and other special files, its git config and hooks, `.codex/`, `.agents/`, `AGENTS.md`, `.envrc` and editor files, all of which the agent could write. Never run Codex, Claude Code, an editor, or a shell with direnv or a git-aware prompt inside a box or a copy of one, live or quarantined, and never run git in a box or a copy, because running them gives that content your full rights; the commands below run git only in a new repository of your own.

1. Make sure no session of the lane runs: stop its programme (`ygg stop <programme>`), or the team lead and each of its workers by node (`ygg stop <node>` for each, since a worker is not stopped with its team lead). `ygg status --json` lists every node in its `nodes` array; a team lead's workers are the nodes whose `parent` is that team lead. Nothing in that scope starts again until you resume it (see [Stopping things](#stopping-things)), and a plain `ygg stop` stops everything.

2. Check that no process still has the box open, for example with `lsof +D "<box>"`, because a process an agent started can outlive it (see [Known gaps](#known-gaps)). An empty `lsof` result shows only that no process holds a file in the box now; it cannot rule out a leftover process that writes to the box by path later.

3. Copy the box to a folder outside the home repository and outside any git checkout, with a copy that does not follow links: `cp -RP "<box>" "<copy>"`, or `rsync -a "<box>/" "<copy>"` (with the trailing slash, so the box's contents land directly in `<copy>`, and without `-L`). Quote every path, as here, because a path may hold spaces.

4. If the copy reports a permission error, the agent made a folder unreadable: run `chmod -R u+rwX "<box>"`, which changes only permissions in the box (a file hard-linked into the box from elsewhere shares its permissions, so they change outside the box too), and copy again into a new destination that does not exist yet, because a second `cp -RP` into the folder the first one made puts the box inside it.

5. Read the copy's files with plain tools, following **Reading a copy** below, and read its commits from a new repository of your own with the commands that follow it.

6. Move or remove the quarantined box only if you want it gone, and only as **Removing a box** below describes. You may also keep it.

7. Resume the lane: run `ygg resume <programme>` if you stopped the programme, or `ygg resume <node>` for each node you stopped (a plain `ygg resume` lifts every stop and pause). The lane's sessions then launch again, in its live box.

**Reading a copy.** Look at the copy with plain tools, and with care:

- List it with `ls -lab` first, and find its regular files with `find "<copy>" -type f -exec ls -ldb {} +`. File names are agent-chosen too, so let `-b` show any control character in them, a newline included, as a visible escape.
- Read only regular files (skip links, FIFOs and device files), and read them with `cat -v "<file>" | less`, so that escape sequences in them do not reach your terminal. Do not open them with plain `less`: a `LESSOPEN` preprocessor in your setup would parse agent-written files. `cat` on a FIFO can wait for ever, and `cat` on a link reads whatever it points at.
- Check with `ls -lab "<copy>"` that `checkout` is a real folder (a link's line starts with `l`): `diff` follows a link named on its command line, whatever `--no-dereference` says. If it is a link, skip the next step. Compare the working files with `diff -rq --no-dereference -x .git "<copy>/checkout" "<home>" > "<out>"`, then check that `diff` exited 0 or 1 (2 means it failed) and read the result with `cat -v "<out>"`. With `--no-dereference`, which the `diff` on current macOS and GNU `diff` 3.3 or later accept, links are compared as links and FIFOs are not opened; plain `diff -r` follows links, so it can read files outside the box. A line saying two files are both named pipes is expected.

Uncommitted changes and ignored files can be read that way, and they are all most boxes hold. Commits that were not received cannot: they are inside git's own files. Never point git at the copy itself (`git -C "<copy>"` or `--git-dir="<copy>/..."`), because git then reads the copy's config, and that config can make git run a program of the agent's choosing in more ways than any list of switches closes. Instead, read the copy's objects from a new, empty repository of your own, made in a folder outside the box and the copy and run from such a folder, which git reads with your config only. Give the copy's path in full (an alternates file resolves a relative path against your new repository, whatever folder you run the command in):

```
git init -q --bare "<inspect>.git"
printf '%s\n' "/full/path/to/<copy>/checkout/.git/objects" > "<inspect>.git/objects/info/alternates"
git --no-pager -c core.commitGraph=false --no-replace-objects --git-dir="<inspect>.git" cat-file --batch-all-objects --batch-check | cat -v
git --no-pager -c core.commitGraph=false --no-replace-objects --git-dir="<inspect>.git" log --pretty=fuller --no-ext-diff --no-textconv --end-of-options '<commit>' | cat -v
```

If your home uses SHA-256 (`git -C "<home>" config --get extensions.objectformat` prints `sha256`), add `--object-format=sha256` to the `git init` line, so your new repository can read the copy's objects.

The third line lists every object in the copy, whether a branch, a detached HEAD, the reflog or nothing points at it; the lines that say `commit` are the commits. Give each to the last line (add `-p` to see each change), and to `git -C "<home>" cat-file -t '<commit>'`, which prints `commit` for one the home already holds and fails for one it lacks. Use only an id of the home's full length (40 hexadecimal characters for SHA-1, 64 for SHA-256), quoted as shown, and no other text from the copy. A missing object ends the log with an error and fetches nothing, because your new repository names no remote. If `ygg status` counts commits for the box that you cannot account for this way, do not remove it.

**Removing a box.** Never move or remove the live box. A quarantined box may be moved out of the lane folder or removed (`rm -rf`) only after you have copied what you need, checked that the copy is complete (the copy command ended without an error, and `diff -rq --no-dereference "<box>" "<copy>"` exited 0 or reported only special files that hold no work: a socket, which `cp -RP` skips, and a named pipe on both sides; check each with `ls -lab`, because any other difference, a named pipe on one side only included, means the copy is not complete). Compare it with the home first too, because commits that were not received, uncommitted changes and ignored files may exist only in that box; the counts `ygg status` shows never prove that it holds nothing.

Leave a box that depends on something outside it in place, and copy it, because a relative path in it stops resolving once it moves.

Every box, live or quarantined, holds its own full copy of the lane's history, plus a working checkout, its own temporary and cache files and whatever the agent built in it, on the host's shared disk. Quarantined boxes pile up until you remove them. An odd clone is replaced at most three times a day per lane; after that the lane holds with an alert until one of those boxes is a day old or moved out of the lane folder. Nothing caps the checks that run out of time; every third one in 24 hours raises a `ygg-clone-replaced` alert, whether or not it replaced the clone.
