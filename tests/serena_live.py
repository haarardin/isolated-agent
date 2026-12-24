"""Optional stdio integration test. Run with Serena 1.7's Python and jedi-language-server on PATH."""
import asyncio
from contextlib import asynccontextmanager
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile
import tomllib

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("deps", ROOT / "scripts/dependencies.py")
deps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deps)


@asynccontextmanager
async def client(root, args):
    params = StdioServerParameters(command=sys.executable, args=args, cwd=root,
                                   env={"HOME": str(root), "PATH": os.environ["PATH"]})
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        tools = {t.name for t in (await session.list_tools()).tools}
        assert {"activate_project", "get_symbols_overview", "read_memory"} <= tools, tools
        yield session


async def call(session, tool, **args):
    result = await session.call_tool(tool, args)
    text = "\n".join(item.text for item in result.content)
    assert not result.isError, text
    return text


async def verify(session, repo):
    text = await call(session, "read_memory", memory_name="identity")
    assert repo.name + "_memory" in text, text
    symbols = await call(session, "get_symbols_overview", relative_path="shared.py")
    assert repo.name + "_function" in symbols, symbols


async def activate(session, repo):
    result = await call(session, "activate_project", project=str(repo))
    assert str(repo) in result, result
    await verify(session, repo)


async def main(root):
    assert shutil.which("jedi-language-server")
    os.environ["SERENA_MULTI_PROJECT"] = "true"
    data = deps.parse(ROOT / "dependencies/examples/go-serena.toml")
    deps.generate(data, root)
    args = tomllib.loads((root / "codex-mcp.toml").read_text())["mcp_servers"]["serena"]["args"]
    args[1] = str(ROOT / "scripts/serena-session.py")
    args[2] = str(Path(sys.executable).with_name("serena"))
    config = root / ".serena/serena_config.yml"
    config.parent.mkdir()
    original = "projects: [/unrelated/checkout]\ntrusted_project_path_patterns: []\n"
    config.write_text(original)
    a, b = root / "alpha", root / "beta"
    for repo in (a, b):
        memories = repo / ".serena/memories"
        memories.mkdir(parents=True)
        (memories / "identity.md").write_text(repo.name + "_memory")
        (repo / ".serena/project.yml").write_text(
            f"project_name: {repo.name}\nlanguage_servers: [python_jedi]\nlanguage_backend: LSP\n")
        (repo / "shared.py").write_text(f"def {repo.name}_function():\n    return 42\n")
    async with client(root, args) as one, client(root, args) as two:
        await activate(one, a)
        await activate(two, a)
        await activate(one, b)
        await verify(two, a)
        await activate(one, a)
    assert config.read_text() == original
    print("Serena stdio: two sessions, A -> B -> A, symbols and memories OK")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(main(Path(tmp)))
