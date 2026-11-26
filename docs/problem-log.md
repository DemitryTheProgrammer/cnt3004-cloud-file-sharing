# Problem Log

Record every non-trivial problem: what happened, why, and the commit that fixed it.
Newest entries at the top.

| # | Date | Problem | Root cause | Resolution | Commit / PR | Reported by |
|---|---|---|---|---|---|---|
| 3 | 2026-11-26 | An empty `.env` setting followed by a comment (`FS_REGISTRATION_CODE=   # optional`) was read as the comment text | The inline-comment rule needed a space before `#`, and an empty value leaves none after trimming | A value starting with `#` is treated as a comment (empty value); added a test | `claude/upbeat-hopper-se605n` | Demitry |
| 2 | 2026-11-23 | Logins for accounts created with `python -m server.auth add` failed with 401 until the server was restarted | `UserStore` read `users.json` only once at server startup | Reload the users file whenever its modification time changes; added tests | `claude/upbeat-hopper-se605n` | Demitry |
| 1 | 2026-11-19 | `.env.example` values like `FS_PORT=5050   # comment` failed to parse as integers | `.env` parser kept inline comments as part of the value | Strip unquoted ` #` comments; quoted values keep `#` literally; added test | Initial scaffold | — |

## Template

```
### N. <short title>
- **Date:**
- **Symptom:** what we observed (error message, logs)
- **Root cause:**
- **Fix:** what changed
- **Commit/PR:** <full URL>
- **How we verified:** test name / manual step
```
