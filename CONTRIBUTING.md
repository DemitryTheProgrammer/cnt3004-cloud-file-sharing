# Contributing

## Workflow

1. Pick or open an issue (use the Feature or Bug template) and assign yourself.
2. Create a branch from an up-to-date `main`:
   ```bash
   git switch main && git pull
   git switch -c feature/<issue#>-short-description
   ```
3. Commit small, focused changes (see conventions below).
4. Run `pytest` and `ruff check --line-length 120 .` locally before pushing.
5. Push and open a pull request; fill in the template and link the issue (`Closes #<n>`).
6. CI must pass and **at least one other team member** must approve before merging.
7. Merge with **Squash and merge**, then delete the branch.

`main` is always deployable to the GCP VM. Never commit directly to `main`.

## Branch names

| Prefix | Use |
|---|---|
| `feature/` | New functionality |
| `fix/` | Bug fixes |
| `docs/` | Documentation only |
| `test/` | Tests only |
| `exp/` | Experiment scripts, results, charts |

## Commit messages

[Conventional Commits](https://www.conventionalcommits.org/) style:

```
<type>(<scope>): <imperative summary, ≤ 72 chars>

<optional body: what and why, wrapped at 72>

Refs #<issue>
```

Types: `feat`, `fix`, `docs`, `test`, `refactor`, `perf`, `chore`, `ci`.
Scopes: `server`, `client`, `protocol`, `auth`, `files`, `metrics`, `report`, `deploy`.

Examples:
- `feat(files): support recursive subfolder delete`
- `fix(server): release client slot when handshake fails`
- `docs(protocol): document DOWNLOAD checksum trailer`

## Code reviews

Reviewers check:
- Does it match [docs/protocol.md](docs/protocol.md)? Protocol changes update the doc **and** `common/protocol.py` in the same PR.
- Shared state touched from client threads is protected by a lock.
- New behavior has a test; concurrency changes have a concurrency test.
- No credentials, `.env`, `users.json`, transferred files, or raw results are committed.
- Errors are returned to the client with the right status code rather than crashing the thread.

Leave actionable comments; approve when you would be comfortable demoing the change.

## Team practices

- Log significant bugs and their fixes in [docs/problem-log.md](docs/problem-log.md).
- Add your meaningful commits/PRs to [docs/contributions.md](docs/contributions.md) as you go.
- Keep only curated CSVs and charts in `results/`; raw runs stay in the git-ignored `results/raw/`.
- Code style: PEP 8, type hints on public functions, docstrings on modules and classes, line length 120.
