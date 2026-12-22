"""Manage a repository token on the host without putting secrets in argv."""
import getpass
import re
import subprocess
import sys
import warnings

from dependencies import check_volume_sources, git_directory, parse, prepare_git


def update(directory, url, remove):
    match = re.fullmatch(r"https://([a-zA-Z0-9.-]+(?::[0-9]+)?)/([\w.-]+(?:/[\w.-]+)+)", url)
    if not match or any(part in (".", "..") for part in match[2].split("/")):
        raise ValueError("Expected an HTTPS clone URL with owner/repository and no user info")
    prepare_git(directory)
    request = f"protocol=https\nhost={match[1].lower()}\npath={match[2]}\n"
    if not remove:
        username = input("Git username: ").strip()
        if not username or any(c in username for c in "\r\n\0"):
            raise ValueError("Invalid Git username")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            token = getpass.getpass("HTTPS token: ")
        if not token or any(c in token for c in "\r\n\0"):
            raise ValueError("Invalid token")
        request += f"username={username}\npassword={token}\n"
    subprocess.run(["git", "credential-store", "--file", str(directory / "credentials"),
                    "erase" if remove else "store"], input=request + "\n", text=True, check=True)


if __name__ == "__main__":
    try:
        check_volume_sources(parse())
        folder = git_directory()
        if not folder:
            sys.exit("Set GIT_CREDENTIALS_DIR or enable AGENT_GIT_CREDENTIALS (remove explicit false)")
        update(folder, input("Exact HTTPS clone URL: ").strip(), sys.argv[1] == "git-credential-remove")
        print("Git credential store updated.")
    except (ValueError, EOFError, OSError, subprocess.CalledProcessError, getpass.GetPassWarning) as exc:
        sys.exit(str(exc) or "Credential update failed")
