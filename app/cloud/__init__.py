"""Cloud storage for the shared library (v0.10.0 onwards).

All shared-library storage goes through one small interface (storage.Storage), so where the files live
can change without touching the rest of the app:

  FolderStorage        today's arrangement: a folder kept in step by Google Drive for desktop
  GoogleDriveStorage   Google Drive through Google's API, signed in with the owner's Google account
                       (decision 29 Nov: "Option A", Studio computers only)
  (later, Option B)    an independent app identity and storage - a new class, nothing else changes

google_auth handles the one-time Google sign-in (OAuth for installed apps, with PKCE and a loopback
redirect) and keeps the refresh token protected with Windows' own data protection (DPAPI).
No AI is involved anywhere here.
"""
