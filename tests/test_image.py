"""Image und Betriebsanleitung passen zusammen (statisch, ohne Stack)."""
import re
from conftest import PROJEKT

DOCKERFILE = (PROJEKT / "Dockerfile").read_text()
_LAB = PROJEKT / "deploy" / "README.md"          # nur im privaten Quell-Repo vorhanden
README = _LAB.read_text() if _LAB.exists() else ""
INSTALL = (PROJEKT / "paket" / "install.sh").read_text()


def test_image_enthaelt_oberflaeche():
    assert re.search(r"^COPY\s+--from=web\s+/web/dist\s+\./web/dist\s*$", DOCKERFILE, re.M)
    assert "METR_WEB_DIST" in (PROJEKT / "app/api/main.py").read_text() and "/srv/web/dist" in (PROJEKT / "app/api/main.py").read_text()
    assert "WORKDIR /srv" in DOCKERFILE


def test_schluessel_gehoert_container_uid():
    uid = re.search(r"USER\s+(\d+)", DOCKERFILE).group(1)
    if README:
        assert re.search(rf"chown\s+{uid}(:{uid})?\s+geheim/schluessel", README)
    # Paket: the key is in .env (METR_SECRET_KEY), no key file to chown; a new backup volume belongs to the container user
    assert "METR_SECRET_KEY=" in INSTALL and "chown" not in INSTALL
    assert re.search(rf"mkdir /sicherung && chown {uid}:{uid} /sicherung", DOCKERFILE)


def test_build_braucht_kein_vorgebautes_web_dist():
    """frischer Klon hat web/dist nie; Oberfläche muss in einer Build-Stufe entstehen."""
    assert not re.search(r"^COPY\s+web/dist\b", DOCKERFILE, re.M)
    assert re.search(r"^FROM\s+(--platform=\S+\s+)?node:\S+\s+AS\s+web\s*$", DOCKERFILE, re.M)
    assert re.search(r"^RUN\s+npm run build", DOCKERFILE, re.M)
    for f in ("index.html", "vite.config.ts", "tsconfig.json"):
        assert re.search(rf"^COPY\s+.*web/{re.escape(f)}", DOCKERFILE, re.M)
        assert (PROJEKT / "web" / f).exists()
    assert "dist" in (PROJEKT / "web/.gitignore").read_text().split()


def test_version_und_standardbefehl():
    assert re.search(r"^ARG VERSION=", DOCKERFILE, re.M) and "METR_BUILD_VERSION=${VERSION}" in DOCKERFILE
    assert DOCKERFILE.rstrip().endswith('CMD ["python", "-m", "app.start"]')   # letzte Stufe = App (Standardziel)
    assert re.search(r"^FROM\s+\S+\s+AS\s+updater\s*$", DOCKERFILE, re.M)
