# GigaLean profile access

## Returning to your profile

In **Researchers**, choose **Sign in** and enter your public handle and private sign-in key. The sidebar and individual profile pages also have a **Sign in** button. If you still have a session from an earlier claim, keep that browser open and follow the ownership verification instructions below.

A first claim starts a 30-day session. Choose **Create sign-in key** and save the key in your password manager. GigaLean shows it only once. To replace it, use **Sign-in key** in **Researchers** or on your profile. Replacing a key invalidates the previous one and signs out other sessions. **Sign out** ends the current session and keeps the public profile and key.

Earlier claims require independent verification once. In the original browser, copy the recovery reference in the **Recover** dialog. Contact the project privately with your public handle and that reference. Keep the dialog open. It checks periodically and when you return to the tab. You can also select **Check approval**. Once approved, the same browser prompts you to **Create sign-in key**. If you already have a key, choose **Sign in with an existing key**. If the original session is gone, provide only your public handle to start verification. Never send a sign-in key or session token.

## Backup emails

1. Sign in and open **Backup emails** on your own profile or in **Researchers**. You can save up to five addresses, including pending ones.
2. Enter an address and select **Add email**. Under **Verify this email**, choose **Request a code from support**. This opens a draft in your email app. Send it from the saved address. If you use webmail, send your public handle and the displayed reference to [GigaLean support](mailto:ricfulop@mit.edu).
3. Support sends a code to the saved address manually. Paste the latest code into the same row and select **Verify** within 24 hours. The address changes from **Pending** to **Verified**.
4. To stop using an address, select **Remove** and confirm. Removing an address also cancels its outstanding code. Re-adding it starts verification again.

These addresses are private to the owner and authorized operators. They stay out of public profiles, search and exports. If you lose your key, contact support from a verified address with only your public handle. Support still checks ownership before a reset. An address or verification code cannot sign you in.

## Client behavior

The portal obtains credentials directly from the profile API. Configuring a different search API does not change the credential destination. A public profile link, a linked GitHub username or an ORCID does not authenticate anyone. GitHub and ORCID browser sign-in remain disabled.

| Request | Behavior |
| --- | --- |
| `POST /api/v1/profiles` | A first claim returns a session. Save that session before retrying any optional imports with the authenticated profile payload when `enrichment_pending` is true. Updates require the matching bearer token. |
| `GET /api/v1/auth/me` | Checks a bearer token. A 401 with `recovery_required` includes the legacy browser reference. |
| `POST /api/v1/auth/key` | An authenticated owner creates or replaces the key. The result includes the only copy of the new plaintext key. |
| `POST /api/v1/auth/login` | Send `handle` and `login_key` in the JSON request body. A successful response returns a new `session_token`. |
| `POST /api/v1/auth/logout` | Send the current session in the Authorization header. Repeating the request is safe. |
| `GET /api/v1/auth/backup-emails` | List the signed-in owner's addresses. |
| `POST /api/v1/auth/backup-emails` | Save `email` as pending. The session determines the owner. |
| `POST /api/v1/auth/backup-emails/verify` | Supply the address `id` and one-time `code`. |
| `POST /api/v1/auth/backup-emails/remove` | Supply the address `id` to delete it. |

These four backup email requests require an owner session. Success returns `ok`, `limit` and `emails` with each entry's `id`, `email` and `verified` flag. A missing or expired session returns 401, an older unverified session returns 403, and an unknown or other owner's reference returns 404. Invalid input returns 400. Duplicate addresses and attempts to exceed the limit return 409. The service returns `Cache-Control: no-store`.

Use `Authorization: Bearer <session_token>` for authenticated requests. The service checks the owner on edits, proof links, account imports, and follow actions. Keep keys and session tokens out of URLs.

## Operator recovery

These commands are for a trusted operator with direct, authorized access to the deployed profile database after the authentication release. They were not run against any real profile. Verify identity independently against a trusted, preexisting contact or institutional record. A recovery reference identifies a browser only. Do not trust that reference, a public handle, or an editable profile link alone. Never request the user's browser token or current key. Do not accept a reference supplied by someone other than the verified owner reading it from their own browser.

Run from the application root with the exact existing absolute database path in `GIGALEAN_PROFILES_DB`. Confirm the application version and database backup before recovery. Use an interactive, private administrator terminal. The operator methods are local Python operations with no public endpoints.

### Verify a requested backup address

Only process an explicit request from the owner. Enter the exact handle and the **backup email** reference for that row. This command displays the stored destination and a one-time code in a private terminal. It does not send mail. Issuing another code invalidates the prior code.

```sh
python3 -c '
import os, sys
from pathlib import Path
from gigalean.profiles import GigaLeanProfileStore
if not (sys.stdin.isatty() and sys.stdout.isatty()):
    raise SystemExit("Use a private interactive terminal.")
db = Path(os.environ["GIGALEAN_PROFILES_DB"]).resolve(strict=True)
store = GigaLeanProfileStore(Path.cwd(), db_path=db)
handle = input("Profile handle without @ ").strip()
reference = input("Backup email reference ").strip()
recipient, code = store.issue_backup_email_code(handle, reference)
print("Saved destination", recipient)
print("One-time code", code)
'
```

Send the code in a new private message solely to the displayed destination. Do not use a supplied reply address, forward the code to a requester elsewhere or include the sign-in key. Tell the recipient to enter the code on their own GigaLean profile only if they initiated the request. The server stores a hash of the code and accepts it once, only for the same signed-in owner and address.

### Use a backup address during recovery

Use `store.verified_backup_emails(handle)` in the same private operator environment to identify current verified contacts. Keep these addresses confidential. Verify current mailbox control by contacting a listed address directly and confirm identity independently before resetting a key. Recheck that the address is still verified before the handoff. Pending addresses, message headers and knowledge of the address alone do not establish ownership.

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

Approval preserves that session's original expiry and revokes sibling sessions. The owner can select **Check approval** or reload the original tab, generate and save a sign-in key, and then test it in a second browser before signing out. If the session has expired, been revoked, or already been promoted, the same reference cannot be reused.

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
