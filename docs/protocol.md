# Protocol Specification (v1)

This document is the exact agreement between `client/` and `server/`. The
implementation lives in `common/protocol.py`; any change here must be made
there too (and vice versa) in the same pull request.

## Transport

* TCP, default port **5050** (`FS_PORT`).
* One connection = one session. The server serves each connection on its own thread.
* All integers in framing are **unsigned 32-bit big-endian** (network byte order).

## Framing

Every control message is a UTF-8 JSON object with a length prefix:

```
+----------------------+------------------------------+
| length (4 bytes, BE) | JSON header (length bytes)   |
+----------------------+------------------------------+
```

* Maximum header size: **65 536 bytes**. Larger announced lengths are a protocol error and the connection is closed.
* The header must be a JSON **object**; anything else is a protocol error.
* File data is **never** embedded in JSON. When a message announces `size` bytes of
  file data, exactly `size` raw bytes follow on the stream, sent in chunks of
  `chunk_size` (default 65 536). Chunking is a sender/receiver buffer detail; the
  receiver reads until it has exactly `size` bytes.

## Message shapes

Request (client → server):

```json
{"cmd": "<COMMAND>", "...": "command-specific fields"}
```

Response (server → client):

```json
{"status": 200, "message": "human readable text", "...": "extra fields"}
```

## Status codes

| Code | Name               | Meaning                                                  |
|-----:|--------------------|----------------------------------------------------------|
| 100  | READY              | Upload accepted; client may now send the file bytes      |
| 200  | OK                 | Success                                                  |
| 400  | BAD_REQUEST        | Unknown command, missing/invalid field, illegal path     |
| 401  | AUTH_FAILED        | Wrong username or password                               |
| 403  | AUTH_REQUIRED      | Command sent before a successful `AUTH`                  |
| 404  | NOT_FOUND          | File, folder, or parent folder does not exist            |
| 405  | REGISTRATION_CLOSED| `REGISTER` sent to a server with account creation turned off |
| 409  | CONFLICT           | Already exists, folder not empty, or path busy           |
| 413  | TOO_LARGE          | Upload exceeds `FS_MAX_FILE_SIZE`                        |
| 422  | CHECKSUM_MISMATCH  | SHA-256 of received data differs from the announced one  |
| 500  | SERVER_ERROR       | Internal error, or server full (sent on connect)         |

## Session lifecycle

1. Client connects. Server immediately sends a welcome:
   `{"status":200,"message":"welcome","version":1,"chunk_size":65536}`
   If the server is at `FS_MAX_CLIENTS`, it instead sends `500 "server busy"` and closes.
2. Client sends `AUTH` (existing account) or `REGISTER` (new account). Every command except `AUTH`,
   `REGISTER` and `QUIT` returns `403` until one succeeds. After **3** failed `AUTH` attempts or wrong
   invite codes, the server closes the connection.
3. Any number of commands.
4. Client sends `QUIT`; server replies `200 "goodbye"` and closes. An idle connection is closed
   after `FS_SOCKET_TIMEOUT` seconds.

## Paths

* Paths are relative to the authenticated user's home folder and use `/` as separator.
* A leading `/` is ignored (`/a.txt` == `a.txt`).
* `..` components, NUL bytes, and names starting with `.upload-` (reserved for in-progress uploads) are rejected with `400`.
* Users can never see or modify another user's files. The only way a file crosses between users is
  `SEND`, which gives the recipient their own copy.

## Commands

### AUTH
```json
→ {"cmd":"AUTH","username":"alice","password":"..."}
← {"status":200,"message":"logged in as alice"}       | 401
```

### REGISTER
```json
→ {"cmd":"REGISTER","username":"newuser","password":"...","code":"<invite code or empty>"}
← {"status":200,"message":"account created; logged in as newuser"}   | 400 | 401 | 405 | 409
```
* Creates the account and logs the connection in as it; no separate `AUTH` is needed.
* Usernames: 1-32 letters, digits, `_`, `.` or `-`. Passwords: at least 8 characters. Otherwise `400`.
* `409` if the username is taken. Names that differ only in letter case count as taken, and an
  existing account is never replaced. Two clients registering the same name at once: exactly one succeeds.
* `405` if the server has `FS_ALLOW_REGISTRATION=false`.
* If the server sets `FS_REGISTRATION_CODE`, `code` must match it, otherwise `401 invalid invite code`.
  Wrong codes count toward the 3-attempt limit.
* Allowed once per connection, and only before logging in (otherwise `400`).

### UPLOAD
```json
→ {"cmd":"UPLOAD","path":"docs/a.pdf","size":1048576,"sha256":"<hex>","overwrite":false}
← {"status":100,"message":"send data"}                 | 400 | 404 | 409 | 413
→ <size raw bytes>
← {"status":200,"message":"upload complete","size":1048576,"sha256":"<hex>"}   | 422
```
* `sha256` is optional but the reference client always sends it.
* If the first reply is not `100`, the client must **not** send the bytes.
* The server writes to a hidden temp file and atomically renames it only after size and
  checksum verification, so a failed or interrupted upload leaves no partial file.
* A concurrent upload or delete of the same path receives `409` rather than waiting.

### DOWNLOAD
```json
→ {"cmd":"DOWNLOAD","path":"docs/a.pdf"}
← {"status":200,"message":"sending","size":1048576}    | 404
← <size raw bytes>
← {"status":200,"message":"download complete","sha256":"<hex>"}
```
The checksum is sent in a trailer so the server reads the file only once. The client
compares it with the hash of the bytes it received and discards the file on mismatch.

### DELETE
```json
→ {"cmd":"DELETE","path":"docs/a.pdf"}
← {"status":200,"message":"deleted"}                   | 404 | 409
```

### SEND
```json
→ {"cmd":"SEND","path":"docs/report.pdf","to":"bob"}
← {"status":200,"message":"sent to bob","to":"bob","saved_as":"Received/from-alice/report.pdf","size":1048576}
                                                          | 400 | 404 | 409
```
* Copies one of the sender's files into the recipient's `Received/from-<sender>/` folder. The sender
  keeps the original; the two copies are independent (deleting one doesn't affect the other).
* If the recipient already has a file of that name from this sender, the copy is saved as
  `name (2).ext`, `name (3).ext`, ... Nothing the recipient received earlier is ever overwritten, even when
  several sends arrive at the same moment.
* The copy is written to a hidden temporary file and renamed into place, so the recipient never sees
  a partial file.
* `404` if the file or the recipient doesn't exist (usernames are exact, including letter case) or
  `path` is a folder; `400` for a missing recipient, sending to yourself, or an illegal path; `409` if the
  recipient has a file where their `Received` folder should be.
* No bytes travel over the network: the server copies the file itself.

### DIR
```json
→ {"cmd":"DIR","path":""}            (empty = home folder)
← {"status":200,"message":"2 entries","entries":[
     {"name":"docs","type":"dir","size":0,"modified":1763568000},
     {"name":"a.txt","type":"file","size":12,"modified":1763568000}]}   | 404
```
Folders are listed first, then files, each alphabetically. `modified` is a Unix timestamp.

### SUBFOLDER
```json
→ {"cmd":"SUBFOLDER","action":"create","path":"docs/2026"}
→ {"cmd":"SUBFOLDER","action":"delete","path":"docs","recursive":false}
← {"status":200,"message":"folder created" | "folder deleted"}   | 400 | 404 | 409
```
`create` requires the parent to exist. `delete` of a non-empty folder requires `recursive: true`.

### QUIT
```json
→ {"cmd":"QUIT"}
← {"status":200,"message":"goodbye"}
```

## Versioning

`version` in the welcome message is incremented for any incompatible change.
Adding optional fields is backward compatible and does not require a bump.
