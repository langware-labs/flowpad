Install the Google Cloud CLI so that `gcloud --version` answers from a fresh shell.

Only Google's own archive is used (`https://dl.google.com/dl/cloudsdk/channels/rapid/downloads/`), one pinned release (594.0.1) checked against its SHA-256 (a newer one needs both changed in `compute_op.json`), unpacked under the user's home with no administrator password and nothing machine-wide: `~/.local/share/flowpad/google-cloud-sdk` with `gcloud`, `gsutil` and `bq` in `~/.local/bin` on macOS and Linux, `%LOCALAPPDATA%\Programs\google-cloud-sdk` on Windows. The Linux and Windows archives bring their own Python; on a Mac, uv installs one.

Installing does not sign in. A person runs `gcloud auth login` themselves; an agent uses only the key its credentials give it.
