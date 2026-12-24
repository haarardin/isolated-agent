"""Manage a repository token on the host without putting secrets in argv."""
import getpass
import os
import re
import subprocess
import sys
import warnings

from dependencies import check_volume_sources, git_directory, parse, prepare_git


def ask_pair():
    username = input("Git username: ").strip()
    if not username or any(c in username for c in "\r\n\0"):
        raise ValueError("Invalid Git username")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        token = getpass.getpass("HTTPS token: ")
    if not token or any(c in token for c in "\r\n\0"):
        raise ValueError("Invalid token")
    return username, token


def matching_urls(host, output):
    return sorted({url for url in output.splitlines()
                   if re.fullmatch(r"https://" + re.escape(host) + r"/(?:[a-zA-Z0-9_.-]+/)+[a-zA-Z0-9_.-]+", url)
                   and not set(url.split("/")[3:]) & {".", ".."}})


def bulk(folder):
    host = os.environ.get("GIT_HTTPS_HOST", "")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
        sys.exit("Set GIT_HTTPS_HOST in .env and run make recreate-agent first")
    result = subprocess.run(["bash", "scripts/compose.sh", "exec", "-T", "agent",
                             "workspace-project", "origins"], capture_output=True, text=True)
    if result.returncode:
        sys.exit("Cannot list repositories. Rebuild and start the agent first.")
    urls = matching_urls(host, result.stdout)
    if not urls:
        sys.exit("No matching HTTPS origins. Check GIT_HTTPS_HOST and recreate the agent.")
    print(*urls, sep="\n")
    if input(f"Store one credential for these {len(urls)} URLs? [y/N] ").lower() != "y":
        sys.exit(0)
    pair = ask_pair()
    for url in urls:
        update(folder, url, False, pair)


def update(directory, url, remove, pair=None):
    match = re.fullmatch(r"https://([a-zA-Z0-9.-]+(?::[0-9]+)?)/([\w.-]+(?:/[\w.-]+)+)", url)
    if not match or any(part in (".", "..") for part in match[2].split("/")):
        raise ValueError("Expected an HTTPS clone URL with owner/repository and no user info")
    prepare_git(directory)
    request = f"protocol=https\nhost={match[1].lower()}\npath={match[2]}\n"
    if not remove:
        username, token = pair or ask_pair()
        request += f"username={username}\npassword={token}\n"
    subprocess.run(["git", "credential-store", "--file", str(directory / "credentials"),
                    "erase" if remove else "store"], input=request + "\n", text=True, check=True)


if __name__ == "__main__":
    try:
        check_volume_sources(parse())
        folder = git_directory()
        if not folder:
            sys.exit("Set GIT_CREDENTIALS_DIR or enable AGENT_GIT_CREDENTIALS (remove explicit false)")
        if sys.argv[1] == "git-credential-all":
            bulk(folder)
        else:
            update(folder, input("Exact HTTPS clone URL: ").strip(), sys.argv[1] == "git-credential-remove")
        print("Git credential store updated.")
    except (ValueError, EOFError, OSError, subprocess.CalledProcessError, getpass.GetPassWarning) as exc:
        sys.exit(str(exc) or "Credential update failed")
