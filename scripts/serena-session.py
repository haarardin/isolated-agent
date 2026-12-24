"""Start Serena stdio with a process-local registry and persistent repository memories."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile


def prepare_session(source, home, yaml):
    # Serena 1.7 persists the complete in-memory project list on registration.
    # Sharing that file across clients can lose registrations and loads unrelated
    # project configurations. Snapshot user settings without registered projects.
    config = source / "serena_config.yml"
    if config.is_symlink():
        raise ValueError("Refusing symlinked Serena config")
    if config.exists():
        settings = yaml.load(config.read_text(encoding="utf-8"))
        if not isinstance(settings, dict):
            raise ValueError("Invalid Serena config")
        settings["projects"] = []
        settings["project_serena_folder_location"] = "$projectDir/.serena"
        # Legacy configs without this key otherwise default to trusting all paths.
        settings.setdefault("trusted_project_path_patterns", [])
        with (home / config.name).open("x", encoding="utf-8") as output:
            yaml.dump(settings, output)
    for name in ("contexts", "modes", "prompt_templates"):
        folder = source / name
        if folder.is_dir() and not folder.is_symlink():
            (home / name).symlink_to(folder, target_is_directory=True)


def main():
    from ruamel.yaml import YAML

    with tempfile.TemporaryDirectory(prefix="serena-", dir="/tmp") as tmp:
        prepare_session(Path.home() / ".serena", Path(tmp), YAML())
        os.environ["SERENA_HOME"] = tmp
        # Run the venv console entry point in this process, keeping stdin,
        # stdout, signals and normal session cleanup under one PID.
        sys.argv = sys.argv[1:]
        cwd = Path.cwd()
        if Path("/workspace") in cwd.parents and (cwd / ".git").exists():
            subprocess.run(["/usr/local/bin/workspace-project", "path", str(cwd.relative_to("/workspace"))],
                           stdout=subprocess.DEVNULL, check=True)
            sys.argv.append("--project=" + str(cwd))
        runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
