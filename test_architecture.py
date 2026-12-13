"""Static cross-file checks (stdlib only, no app imports): the wiring between compose, Dockerfile, Vite, CORS and
the Python modules that has to stay consistent or the stack breaks at runtime.

Run from the repo root: `python -m unittest test_architecture`.
"""
import ast
import re
import tomllib
import unittest
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def compose():
    """Minimal docker-compose.yml reader: {service: {key: "scalar" | ["list item", ...]}}.

    Only handles what this file uses: `services:` > service > key with a scalar value or a `- item` list.
    """
    services, svc, key = {}, None, None
    for raw in read("docker-compose.yml").splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip() or line.strip() == "services:":
            continue
        indent = len(line) - len(line.lstrip())
        text = line.strip()
        if indent == 2 and text.endswith(":"):
            svc, key = text[:-1], None
            services[svc] = {}
        elif indent == 4 and svc:
            name, _, value = text.partition(":")
            key = name
            services[svc][key] = [] if not value.strip() else value.strip()
        elif text.startswith("- ") and svc and key and isinstance(services[svc][key], list):
            services[svc][key].append(text[2:].strip().strip('"').strip("'"))
    return services


def env_of(service):
    out = {}
    for item in compose()[service].get("environment", []):
        name, _, value = item.partition("=")
        out[name] = value
    return out


def python_sources():
    return [p for p in ROOT.glob("*.py") if not p.name.startswith(("test_", "verify_"))]


def env_defaults(var):
    """Every literal default passed to os.environ.get/os.getenv for `var`, as {value: [files]}."""
    found = {}
    for path in python_sources():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or len(node.args) < 2:
                continue
            name, default = node.args[:2]
            if (ast.unparse(node.func) in ("os.environ.get", "os.getenv") and isinstance(name, ast.Constant)
                    and name.value == var and isinstance(default, ast.Constant)):
                found.setdefault(default.value, []).append(path.name)
    return found


def cors_default_origins():
    tree = ast.parse(read("app.py"))
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and ast.unparse(node.func) == "os.getenv" and len(node.args) == 2
                and ast.unparse(node.args[0]) == "'OPENSHORTS_CORS_ORIGINS'"):
            return [o.strip() for o in ast.literal_eval(node.args[1]).split(",") if o.strip()]
    raise AssertionError("app.py no longer reads OPENSHORTS_CORS_ORIGINS with a literal default")


class ComposeWiringTests(unittest.TestCase):
    def test_published_ports_are_loopback_only(self):
        # an unauthenticated API and its media mount must not be reachable from the LAN
        for name, svc in compose().items():
            for mapping in svc.get("ports", []):
                self.assertRegex(mapping, r"^127\.0\.0\.1:\d+:\d+$", f"{name} publishes {mapping!r} beyond loopback")

    def test_dashboard_proxy_targets_the_backend_service_and_port(self):
        services = compose()
        backend_ports = {m.rsplit(":", 1)[1] for m in services["backend"]["ports"]}
        cmd = re.search(r'CMD \[.*"--port",\s*"(\d+)"', read("Dockerfile"))
        self.assertIsNotNone(cmd, "Dockerfile CMD no longer starts uvicorn with --port")
        self.assertEqual({cmd.group(1)}, backend_ports, "published container port != uvicorn --port")
        targets = re.findall(r"target:\s*'([^']+)'", read("dashboard/vite.config.js"))
        self.assertTrue(targets, "no proxy targets found in vite.config.js")
        for target in targets:
            url = urlparse(target)
            self.assertIn(url.hostname, services, f"proxy host {url.hostname!r} is not a compose service")
            self.assertEqual(str(url.port), cmd.group(1), f"proxy {target} does not reach the backend port")

    def test_default_cors_origins_cover_the_dashboard_ports(self):
        defaults = cors_default_origins()
        _, published, container = compose()["frontend"]["ports"][0].split(":")
        for port in (published, container):  # via compose, and `npm run dev` straight on the Vite port
            for host in ("localhost", "127.0.0.1"):
                self.assertIn(f"http://{host}:{port}", defaults)

    def test_backend_container_reaches_ollama_on_the_host(self):
        host = urlparse(env_of("backend")["OLLAMA_HOST"]).hostname
        self.assertEqual(host, "host.docker.internal")
        # Linux has no built-in host.docker.internal; compose must map it
        self.assertIn("host.docker.internal:host-gateway", compose()["backend"].get("extra_hosts", []))


class CorsTests(unittest.TestCase):
    def middleware_kwargs(self):
        for node in ast.walk(ast.parse(read("app.py"))):
            if (isinstance(node, ast.Call) and ast.unparse(node.func) == "app.add_middleware"
                    and node.args and ast.unparse(node.args[0]) == "CORSMiddleware"):
                return {kw.arg: kw.value for kw in node.keywords}
        raise AssertionError("CORSMiddleware is no longer registered in app.py")

    def test_cors_is_an_explicit_allowlist_without_credentials(self):
        # wildcard origin + credentials makes Starlette echo any Origin with credentials allowed
        kwargs = self.middleware_kwargs()
        credentials = kwargs.get("allow_credentials")
        self.assertTrue(credentials is None or (isinstance(credentials, ast.Constant) and credentials.value is False),
                        "allow_credentials must stay False; the API has no cookie session")
        self.assertNotIn("*", cors_default_origins())
        origins = kwargs["allow_origins"]
        self.assertFalse(isinstance(origins, ast.List) and any(
            isinstance(e, ast.Constant) and e.value == "*" for e in origins.elts), "wildcard allow_origins")


class ConfigDriftTests(unittest.TestCase):
    def test_compose_model_defaults_match_llm_client(self):
        env = env_of("backend")
        vision = re.fullmatch(r"\$\{OLLAMA_VISION_MODEL:-([^}]+)\}", env["OLLAMA_VISION_MODEL"])
        self.assertIsNotNone(vision, "compose OLLAMA_VISION_MODEL must be ${OLLAMA_VISION_MODEL:-<default>}")
        for var, compose_value in (("OLLAMA_MODEL", env["OLLAMA_MODEL"]), ("OLLAMA_VISION_MODEL", vision.group(1))):
            defaults = env_defaults(var)
            self.assertEqual(list(defaults), [compose_value], f"{var}: code defaults {defaults} vs compose {compose_value!r}")
            self.assertEqual(defaults[compose_value], ["llm_client.py"], f"{var} default must live only in llm_client.py")

    def test_ollama_host_default_has_one_value(self):
        self.assertEqual(len(env_defaults("OLLAMA_HOST")), 1, env_defaults("OLLAMA_HOST"))

    def test_requirements_txt_matches_pyproject_dependencies(self):
        # Dockerfile installs requirements.txt; uv and CI use pyproject.toml. They list the same packages.
        def norm(spec):
            spec = spec.strip().replace(" ", "")
            name = re.split(r"[=<>!~\[]", spec, maxsplit=1)[0]
            return re.sub(r"[-_.]+", "-", name).lower() + spec[len(name):]

        pyproject = {norm(d) for d in tomllib.loads(read("pyproject.toml"))["project"]["dependencies"]}
        lines = (ln.strip() for ln in read("requirements.txt").splitlines())
        requirements = {norm(ln) for ln in lines if ln and not ln.startswith("#")}
        self.assertEqual(requirements - pyproject, set(), "only in requirements.txt")
        self.assertEqual(pyproject - requirements, set(), "only in pyproject.toml")


if __name__ == "__main__":
    unittest.main()
