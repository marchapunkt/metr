"""Static consistency checks between scripts, docs, configuration and code. No containers, no database.

They find damage that a mechanical rename leaves behind and that no unit test notices because only the real call
fails (for example `python -m app.secret newValue` in the add-on start script, where the module offers `new`).
Runs in the lab layout and in the exported layout (files that do not exist in a layout are skipped).
"""
import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP_DIRS = {"node_modules", "dist", "__pycache__", ".git", "tasks", "deploy", "screenshots"}
TEXT_SUFFIX = {".sh", ".ps1", ".yml", ".yaml", ".md", ".py", ".env", ".example", ".txt", ".json", ".ts", ".tsx", ".mjs", ".sql", ""}


def files(*under, suffixes=None):
    """Text files of the project (without node_modules, tasks and the lab-only folder deploy)."""
    out = []
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        if not p.is_file() or any(x in SKIP_DIRS for x in rel.parts) or p.name == "package-lock.json":
            continue
        if under and not any(str(rel).startswith(u) for u in under):
            continue
        if p.suffix not in (suffixes or TEXT_SUFFIX) and p.name not in ("Dockerfile", ".env.example"):
            continue
        out.append(p)
    return out


def read(p):
    return p.read_text(encoding="utf-8", errors="ignore")


def module_file(module):
    """app.collector.discovery -> app/collector/discovery.py; app.collector -> app/collector/__main__.py"""
    base = ROOT.joinpath(*module.split("."))
    for c in (base.with_suffix(".py"), base / "__main__.py"):
        if c.exists():
            return c
    return None


# ---------- 1. Calls of `python -m app.<module> <command> --option` against what the module offers ----------
CALL = re.compile(r"(?<=\s)-m (app(?:\.\w+)*)((?:[ \t]+[^\s`'\"|;&<>()\\]+)*)")


LIST_CALL = re.compile(r'"-m",\s*"(app(?:\.\w+)*)"((?:,\s*"[^"]*")*)')


def test_python_module_calls_use_existing_modules_commands_and_options():
    problems = []
    for p in files("app", "package", "homeassistant", "docs", "updater", "veroeffentlichen", "tests/", "Dockerfile", "README", ".github"):
        if p.suffix == ".py" and p.parts[-2] == "tests":
            continue   # test code calls the modules with its own argument lists and is run anyway
        text = read(p)
        calls = [(m.group(1), m.group(2).split()) for m in CALL.finditer(text)]
        # list form in Compose and Dockerfile: ["python", "-m", "app.backup", "loop"]
        calls += [(m.group(1), re.findall(r'"([^"]*)"', m.group(2))) for m in LIST_CALL.finditer(text)]
        for module, rest in calls:
            if module == "app":
                continue   # prose such as `python -m app.*`, not a call
            src = module_file(module)
            where = f"{p.relative_to(ROOT)}: -m {module} {' '.join(rest)}"
            if src is None:
                problems.append(f"{where}: no such module")
                continue
            code = read(src)
            for tok in rest[:2]:   # command or kind first; later words are prose
                if tok.startswith("-"):
                    tok = tok.split("=")[0]
                elif not re.fullmatch(r"[a-z][A-Za-z-]*", tok):
                    continue   # placeholder, file name, value
                if not re.search(r"[\"']" + re.escape(tok) + r"[\"']", code):
                    problems.append(f"{where}: '{tok}' is not offered by {src.relative_to(ROOT)}")
    assert not problems, "\n".join(problems)


# ---------- 2. argparse: names read from the parsed arguments must exist ----------
def _dest(call):
    for kw in call.keywords:
        if kw.arg == "dest" and isinstance(kw.value, ast.Constant):
            return kw.value.value
    names = [a.value for a in call.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    if not names:
        return None
    long = [n for n in names if n.startswith("--")]
    return (long[0] if long else names[0]).lstrip("-").replace("-", "_")


def test_argparse_names_match_their_use():
    problems = []
    for p in files("app", "updater", "tests", "web", "veroeffentlichen", suffixes={".py"}):
        try:
            tree = ast.parse(read(p))
        except SyntaxError:
            continue
        for fn in [tree] + [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            body = fn.body
            dests, holders, dynamic = set(), set(), False
            for stmt in body:
                for n in ast.walk(stmt):
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "add_argument":
                        d = _dest(n)
                        if d:
                            dests.add(d)
                        else:
                            dynamic = True   # names built at run time: cannot be checked
                    if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Attribute) \
                            and n.value.func.attr == "parse_args" and isinstance(n.targets[0], ast.Name):
                        holders.add(n.targets[0].id)
            if not dests or not holders or dynamic:
                continue
            for stmt in body:
                for n in ast.walk(stmt):
                    if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in holders and n.attr not in dests \
                            and not n.attr.startswith("_"):
                        problems.append(f"{p.relative_to(ROOT)}:{n.lineno}: {n.value.id}.{n.attr} is not an argument (offered: {sorted(dests)})")
    assert not problems, "\n".join(problems)


# ---------- 3. METR_* variables: what is set is read somewhere; what is documented is read somewhere ----------
VAR = re.compile(r"\bMETR_[A-Z0-9_]*[A-Z0-9]\b")


def _all_vars(paths):
    found = {}
    for p in paths:
        for v in set(VAR.findall(read(p))):
            found.setdefault(v, set()).add(p.relative_to(ROOT).as_posix())
    return found


def _readers():
    """Variables a program or script reads: in the code, as ${VAR} / $VAR in Compose and shell scripts, as a setting name in install.ps1."""
    r = set()
    for p in files("app", "updater", suffixes={".py"}):
        r |= set(VAR.findall(read(p)))
    for p in files("web/src", "web/dev", suffixes={".ts", ".tsx", ".mjs"}):
        r |= set(VAR.findall(read(p)))
    for name in ("package/docker-compose.yml", "package/install.sh", "package/install.ps1", "homeassistant/metr/run.sh",
                 "homeassistant/metr/Dockerfile", "homeassistant/metr/config.yaml"):
        p = ROOT / name
        if p.exists():
            t = read(p)
            r |= {v for v in VAR.findall(t) if re.search(r"\$\{?" + v + r"\b|'" + v + "'|\\$env:" + v + r"\b", t)}
    return r


def _setters():
    """Variables a configuration sets: .env.example, the environment of the Compose services, the add-on start script."""
    s = {}
    for name, pattern in (("package/.env.example", r"^(METR_[A-Z0-9_]*[A-Z0-9])="),
                          ("package/docker-compose.yml", r"^\s+(METR_[A-Z0-9_]*[A-Z0-9]):"),
                          ("homeassistant/metr/run.sh", r"(?:^|\s)(METR_[A-Z0-9_]*[A-Z0-9])=")):
        p = ROOT / name
        if p.exists():
            for v in re.findall(pattern, read(p), re.M):
                s.setdefault(v, set()).add(name)
    return s


def test_set_variables_are_read():
    readers = _readers()
    orphans = {v: sorted(w) for v, w in _setters().items() if v not in readers}
    assert not orphans, f"set in the configuration but read nowhere (renamed in the code?): {orphans}"


def test_documented_variables_are_read():
    readers = _readers()
    docs = [p for p in files("package", "docs", "homeassistant", "README", suffixes={".md"})]
    docs += [p for p in [ROOT / "homeassistant/metr/DOCS.md"] if p.exists()]
    orphans = {v: sorted(w) for v, w in _all_vars(docs).items()
               if v not in readers and not v.startswith("METR_TEST") and v not in DOC_ONLY}
    assert not orphans, f"documented but read nowhere: {orphans}"


# Mentioned in documents without being a setting of the program: prefixes and examples
DOC_ONLY = {"METR_DB", "METR_E2E"}


# ---------- 4. Compose service names in documents and scripts ----------
def test_compose_service_names_exist():
    compose = ROOT / "package/docker-compose.yml"
    if not compose.exists():
        return
    services = set(re.findall(r"^  ([a-z][\w-]*):\s*$", read(compose).split("\nservices:")[1].split("\nvolumes:")[0], re.M))
    assert {"db", "collector", "app", "backup", "updater"} <= services, services
    problems = []
    takes_value = {"-e", "--env", "-u", "--user", "-w", "--workdir", "--index"}
    for p in files("package", "docs", "README", "homeassistant", "veroeffentlichen", "updater", "tests/", suffixes={".md", ".sh"}):
        for m in re.finditer(r"compose (?:exec|logs|restart|up|stop|start|run|cp)\b([^\n`|;&]*)", read(p)):
            toks, i = m.group(1).split(), 0
            while i < len(toks) and toks[i].startswith("-"):
                i += 2 if toks[i] in takes_value else 1
            if i < len(toks) and re.fullmatch(r"[a-z][\w-]*", toks[i]) and toks[i] not in services:
                problems.append(f"{p.relative_to(ROOT)}: compose ... {toks[i]} (services: {sorted(services)})")
    assert not problems, "\n".join(problems)


# ---------- 5. Paths in documents ----------
def test_paths_named_in_documents_exist():
    problems = []
    lab_only = ("veroeffentlichen/", "deploy/")   # not part of the exported layout
    for p in files("package", "docs", "README", "homeassistant", "web/README", "CONTRIBUTING", "SECURITY", suffixes={".md"}):
        for tok in set(re.findall(r"`((?:package|homeassistant|tests|docs|app|updater|web/src|web/dev)/[\w./-]+\.[a-z]+)`", read(p))):
            if tok.startswith(lab_only):
                continue
            if not (ROOT / tok).exists():
                problems.append(f"{p.relative_to(ROOT)}: `{tok}`")
    assert not problems, "\n".join(problems)


# ---------- 6. PowerShell options named in documents ----------
def test_install_ps1_options_named_in_documents_exist():
    ps1 = ROOT / "package/install.ps1"
    if not ps1.exists():
        return
    params = {m.lower() for m in re.findall(r"\[string\]\$(\w+)", read(ps1).split("param(")[1].split(")")[0])}
    problems = []
    for p in files("package", "README", suffixes={".md"}):
        for line in read(p).splitlines():
            if "install.ps1" not in line and "-Version" not in line and "-IngestPort" not in line:
                continue
            for o in re.findall(r"(?<![\w-])-([A-Z][a-zA-Z]+)\b", line):
                if o.lower() not in params and o not in {"ExecutionPolicy", "File", "UseBasicParsing", "OutFile", "Bypass", "ErrorAction"}:
                    problems.append(f"{p.relative_to(ROOT)}: -{o} (install.ps1 offers {sorted(params)})")
    assert not problems, "\n".join(problems)


# ---------- 7. Home Assistant add-on: options read by the start script, schema and translations ----------
def test_addon_options_read_by_run_sh_are_in_the_schema():
    cfg, run = ROOT / "homeassistant/metr/config.yaml", ROOT / "homeassistant/metr/run.sh"
    if not cfg.exists() or not run.exists():
        return
    schema = set(re.findall(r"^  (\w+):", read(cfg).split("\nschema:")[1], re.M))
    read_options = set(re.findall(r"\$\(opt (\w+)\)", read(run)))
    assert read_options, "run.sh reads no options"
    assert read_options <= schema, f"run.sh reads options that config.yaml does not offer: {sorted(read_options - schema)}"
    assert schema <= read_options, f"options offered in config.yaml but never read by run.sh: {sorted(schema - read_options)}"
