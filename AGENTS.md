# rex-worktree (`rex-wt` CLI) for coding agents

`rex-worktree` manages Git worktrees natively inside [Rex](https://www.superlogical.com/rex)
using the **1 Repo = 1 Session, 1 Worktree = 1 Tab** model.

## CLI reference

```sh
rex-wt list [--repo DIR] [--json]               # list all worktrees with branch, dirty, unpushed status
rex-wt bases [--repo DIR] [--json]              # list candidate base branches
rex-wt new [NAME] [BASE] [--auto] [--copy .env] # create worktree & open a Rex Tab under the repo Session
rex-wt inspect [--repo DIR] [--json]            # check main-repo guard, dirty files, and unpushed commits
rex-wt remove [PATH] [--fast] [--delete-branch] # safely remove a linked worktree (never deletes main repo)
rex-wt prune [--repo DIR] [--dry-run] [--json]  # prune stale git metadata and leftover .deleting-* trash
rex-wt doctor [--json]                          # verify git, rex, rex-wt, Lua plugin setup, and the active worktree backend
rex-wt new NAME BASE --backend auto|wt|git      # also accepted by `remove`; env REX_WORKTREE_BACKEND, REX_WORKTREE_WT_BIN="" disables wt
rex-wt update [--check] [--force]               # update rex-worktree from GitHub
```

## Safety rules

- `rex-wt inspect` and `remove` **always refuse** to delete the main repository, `/`, `$HOME`, or a submodule. A linked worktree is identified by `--git-dir != --git-common-dir`; a submodule's `.git` is a file too, so never use "`.git` is a file" as the test.
- Never pass `--force` unless the user explicitly asks to discard uncommitted edits or unpushed commits.
- Prefer `--fast` on large repositories (with `node_modules` / build artifacts) — with the **git** backend it atomically moves the worktree aside in `<1ms`, runs `git worktree prune`, and deletes the directory tree asynchronously in the background. With the **wt** backend `--fast` only passes through to `wt remove` (async unless wt blocks), so the `<1ms` promise does not apply there.
- `rex-wt new NAME BASE` on a branch that already exists checks that branch out as-is: the requested base is ignored, the JSON reports the real start in `base_ref` (plus `base_ref_requested`), and a warning goes to stderr.
- `install.sh` honours `REX_WORKTREE_REF=<tag|ref>` to pin the checkout; `rex-wt update` sets it from the release tag it downloaded and refuses to install when the latest version cannot be resolved (use `--force` to install `main` HEAD).
