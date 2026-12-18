#!/usr/bin/env bash
# Install the system packages Manim needs on the Ubuntu CI runners.
#
# Ubuntu mirrors sometimes return HTTP 503 for a few minutes (CI run
# 44515597890 failed this way). apt retries each download, and the whole
# update and install are retried with a growing pause before the job fails.
set -euo pipefail

packages=(
  build-essential python3-dev libcairo2-dev libpango1.0-dev pkg-config ffmpeg
  texlive-latex-base texlive-latex-extra texlive-fonts-recommended texlive-science
  tipa dvisvgm dvipng ghostscript cm-super fonts-dejavu-core fontconfig
)
apt_options=(-o Acquire::Retries=5 -o Acquire::http::Timeout=60)
attempts=${APT_ATTEMPTS:-3}
pause=${APT_RETRY_PAUSE_SECONDS:-60}

for ((attempt = 1; attempt <= attempts; attempt++)); do
  if sudo apt-get "${apt_options[@]}" update && sudo apt-get "${apt_options[@]}" install -y "${packages[@]}"; then
    sudo fc-cache -f
    exit 0
  fi
  if ((attempt < attempts)); then
    echo "::warning::Installing Manim system packages failed (attempt ${attempt} of ${attempts}); retrying in $((attempt * pause)) s."
    sleep $((attempt * pause))
  fi
done
echo "::error::Could not install Manim system packages after ${attempts} attempts. An Ubuntu mirror may be unavailable; rerun the job later."
exit 1
