# GigaLean profile access

## Returning to your profile

In **Researchers**, choose **Sign in** and enter your public handle and private sign-in key. The sidebar and individual profile pages also have a **Sign in** button. If you still have a session from an earlier claim, keep that browser open and follow the ownership verification instructions below.

A first claim starts a 30-day session. Choose **Create sign-in key** and save the key in your password manager. GigaLean shows it only once. To replace it, use **Sign-in key** in **Researchers** or on your profile. Replacing a key invalidates the previous one and signs out other sessions. **Sign out** ends the current session and keeps the public profile and key.

Earlier claims require independent verification once. On the original browser, copy the recovery reference in the **Recover** dialog. Contact the project privately with your public handle and that reference. If the original session is gone, provide only your public handle to start verification. Never send a sign-in key or session token.

## Client behavior

The portal obtains credentials directly from the profile API. Configuring a different search API does not change the credential destination. A public profile link, a linked GitHub username or an ORCID does not authenticate anyone. GitHub and ORCID browser sign-in remain disabled.

| Request | Behavior |
| --- | --- |
| `POST /api/v1/profiles` | A first claim returns a session. Save that session before retrying any optional imports with the authenticated profile payload when `enrichment_pending` is true. Updates require the matching bearer token. |
| `GET /api/v1/auth/me` | Checks a bearer token. A 401 with `recovery_required` includes the legacy browser reference. |
| `POST /api/v1/auth/key` | An authenticated owner creates or replaces the key. The result includes the only copy of the new plaintext key. |
| `POST /api/v1/auth/login` | Send `handle` and `login_key` in the JSON request body. A successful response returns a new `session_token`. |
| `POST /api/v1/auth/logout` | Send the current session in the Authorization header. Repeating the request is safe. |

Use `Authorization: Bearer <session_token>` for authenticated requests. The service checks the owner on edits, proof links, account imports, and follow actions. Keep keys and session tokens out of URLs.

## Operator recovery

These commands are for a trusted operator with direct, authorized access to the deployed profile database after the authentication release. They were not run against any real profile. Verify identity independently against a trusted, preexisting contact or institutional record. A recovery reference identifies a browser only. Do not trust that reference, a public handle, or an editable profile link alone. Never request the user's browser token or current key. Do not accept a reference supplied by someone other than the verified owner reading it from their own browser.

Run from the application root with the exact existing absolute database path in `GIGALEAN_PROFILES_DB`. Confirm the application version and database backup before recovery. Use an interactive, private administrator terminal. Both methods are local Python operations. There is no public authorization endpoint for either.

### Owner still has a valid legacy browser

Ask the owner to keep the same browser session open. After verifying identity, obtain the exact handle and the 24-character recovery reference displayed to that owner. Approve only that pair.

```sh
python3 -c '
import os
from pathlib import Path
from gigalean.profiles import GigaLeanProfileStore
db = Path(os.environ["GIGALEAN_PROFILES_DB"]).resolve(strict=True)
store = GigaLeanProfileStore(Path.cwd(), db_path=db)
handle = input("Verified profile handle without @ ").strip()
reference = input("Recovery reference from the verified browser ").strip()
store.approve_legacy_session(handle, reference)
'
```

Approval preserves that session's original expiry and revokes sibling sessions. The owner should reload the same browser, generate and save a sign-in key, and then test it in a second browser before signing out. If the session has expired, been revoked, or already been promoted, the same reference cannot be reused.

### No usable browser or key

Only after independently verifying the owner and confirming a reset, issue a replacement key. This revokes all sessions and any previous key. Use an existing private handoff directory owned by the operator, ideally on an encrypted ephemeral filesystem. The command prints a file path and never prints the secret.

```sh
python3 -c '
import os, tempfile
from pathlib import Path
from gigalean.profiles import GigaLeanProfileStore
db = Path(os.environ["GIGALEAN_PROFILES_DB"]).resolve(strict=True)
store = GigaLeanProfileStore(Path.cwd(), db_path=db)
handle = input("Verified profile handle without @ ").strip()
folder = Path(input("Private handoff directory ").strip()).resolve(strict=True)
if not folder.is_dir() or folder.stat().st_uid != os.geteuid() or folder.stat().st_mode & 0o077:
    raise SystemExit("The directory must be private and owned by the operator.")
with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as dst:
    dst.write(store.provision_login_key(handle) + "\n")
print(dst.name)
'
```

Transfer the key using an approved private, one-time secret-sharing channel. Have the owner replace it from the new session, save their new key, and confirm access. Dispose of the handoff file under the organization's credential handling policy. Keep credentials out of tickets, chat, shell arguments and logs.
