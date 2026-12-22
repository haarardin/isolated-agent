"""Clone one checkout inside the existing agent. Model usage is opt-in."""
import os
import re
import subprocess
import sys
import dependencies as deps


def main():
    url = os.environ.get("URL", "")
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?/(?:[\w.-]+/)+[\w.-]+", url, re.ASCII):
        raise ValueError("Use make project-add URL=https://host/owner/repo.git [PROJECT=name]")
    name = os.environ.get("PROJECT") or url.split("/")[-1].removesuffix(".git")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", name):
        raise ValueError("Specify a direct checkout name with PROJECT=name")
    knowledge = os.environ.get("AGENT_KNOWLEDGE", "false")
    generate = os.environ.get("GENERATE", "ask")
    if generate not in ("true", "false", "ask"):
        raise ValueError("GENERATE must be true or false")
    can_generate = knowledge == "true" and deps.agent_enabled(deps.parse(), "codex")
    if generate == "true" and not can_generate:
        raise ValueError("Generation requires Codex and AGENT_KNOWLEDGE=true")
    subprocess.run(["bash", "scripts/compose.sh", "exec", "-T", "agent",
                    "workspace-project", "add", url, name, knowledge], check=True)
    print(f"Open with make agent PROJECT={name}")
    if can_generate and generate == "ask" and sys.stdin.isatty():
        generate = "true" if input("Generate documentation with Codex? [y/N] ").lower() == "y" else "false"
    if generate == "true":
        subprocess.run(["make", "knowledge-generate", "PROJECT=" + name], check=True)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, EOFError) as exc:
        sys.exit(str(exc))
    except subprocess.CalledProcessError:
        sys.exit("Project onboarding failed; inspect make projects before retrying.")
