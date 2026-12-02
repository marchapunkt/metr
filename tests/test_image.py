"""Image and operating guide match (static, without a stack)."""
import re
from conftest import PROJECT

DOCKERFILE = (PROJECT / "Dockerfile").read_text()
_LAB = PROJECT / "deploy" / "README.md"          # present only in the private source repo
README = _LAB.read_text() if _LAB.exists() else ""
INSTALL = (PROJECT / "package" / "install.sh").read_text()


def test_image_contains_ui():
    assert re.search(r"^COPY\s+--from=web\s+/web/dist\s+\./web/dist\s*$", DOCKERFILE, re.M)
    assert "METR_WEB_DIST" in (PROJECT / "app/api/main.py").read_text() and "/srv/web/dist" in (PROJECT / "app/api/main.py").read_text()
    assert "WORKDIR /srv" in DOCKERFILE


def test_key_belongs_to_container_uid():
    uid = re.search(r"USER\s+(\d+)", DOCKERFILE).group(1)
    if README:
        assert re.search(rf"chown\s+{uid}(:{uid})?\s+geheim/schluessel", README)
    # Package: the key is in .env (METR_SECRET_KEY), no key file to chown; a new backup volume belongs to the container user
    assert "METR_SECRET_KEY=" in INSTALL and "chown" not in INSTALL
    assert re.search(rf"mkdir /backup && chown {uid}:{uid} /backup", DOCKERFILE)


def test_build_needs_no_prebuilt_web_dist():
    """A fresh clone never has web/dist; the UI must be built in a build stage."""
    assert not re.search(r"^COPY\s+web/dist\b", DOCKERFILE, re.M)
    assert re.search(r"^FROM\s+(--platform=\S+\s+)?node:\S+\s+AS\s+web\s*$", DOCKERFILE, re.M)
    assert re.search(r"^RUN\s+npm run build", DOCKERFILE, re.M)
    for f in ("index.html", "vite.config.ts", "tsconfig.json"):
        assert re.search(rf"^COPY\s+.*web/{re.escape(f)}", DOCKERFILE, re.M)
        assert (PROJECT / "web" / f).exists()
    assert "dist" in (PROJECT / "web/.gitignore").read_text().split()


def test_version_and_default_command():
    assert re.search(r"^ARG VERSION=", DOCKERFILE, re.M) and "METR_BUILD_VERSION=${VERSION}" in DOCKERFILE
    assert DOCKERFILE.rstrip().endswith('CMD ["python", "-m", "app.start"]')   # last stage = app (default target)
    assert re.search(r"^FROM\s+\S+\s+AS\s+updater\s*$", DOCKERFILE, re.M)
