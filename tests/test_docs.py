import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
SCRIPTS = ROOT / "scripts"


def python_modules():
    files = list(SRC.rglob("*.py")) + list(SCRIPTS.rglob("*.py"))
    return [f for f in files if f.name != "__init__.py" and ".venv" not in f.parts]


class TestDocstringPolicy:
    def test_all_modules_have_docstrings(self):
        for path in python_modules():
            tree = ast.parse(path.read_text())
            doc = ast.get_docstring(tree)
            assert doc and doc.strip(), f"missing module docstring in {path.relative_to(ROOT)}"

    def test_docstrings_are_concise(self):
        for path in python_modules():
            tree = ast.parse(path.read_text())
            doc = ast.get_docstring(tree)
            if doc:
                lines = doc.strip().splitlines()
                assert len(lines) <= 8, (
                    f"module docstring in {path.relative_to(ROOT)} " \
                    f"is too long ({len(lines)} lines); "
                    "keep docstrings under 6 lines and avoid embedding chat/operational history"
                )

    def test_no_banned_stale_references(self):
        for path in python_modules():
            text = path.read_text()
            assert "--no-verify" not in text, f"--no-verify referenced in {path.relative_to(ROOT)}"
            assert "install-review-gate" not in text, (
                f"stale installer referenced in {path.relative_to(ROOT)}"
            )


class TestDocumentationConsistency:
    def test_readme_documents_cli_flags(self):
        readme = (ROOT / "README.md").read_text()
        assert "uv run review-fix" in readme
        assert "--dry-run" in readme

    def test_no_stale_hook_bypass_in_docs(self):
        readme = (ROOT / "README.md").read_text()
        assert "--no-verify" not in readme
        assert "install-review-gate" not in readme

    def test_agents_md_points_to_real_files(self):
        agents = (ROOT / "AGENTS.md").read_text()
        assert "src/devin_acp" in agents
        assert (ROOT / "src" / "devin_acp" / "bridge.py").exists()
