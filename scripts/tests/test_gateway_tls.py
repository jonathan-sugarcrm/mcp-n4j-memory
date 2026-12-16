"""Keeps the TLS override's gateway Caddyfile in step with the base file.

docker-compose.tls.yml repeats the mcp-gateway Caddyfile with one extra `tls` line. If a route
is added to docker-compose.yml and not to the override, the TLS deployment silently serves the
old routes. These tests fail on that drift.
"""
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


class _Loose(yaml.SafeLoader):
    """Compose tags such as !override and !reset are read as plain values."""


def _any_tag(loader, suffix, node):
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    return loader.construct_scalar(node)


_Loose.add_multi_constructor("!", _any_tag)


def _load(path):
    return yaml.load((ROOT / path).read_text(encoding="utf-8"), Loader=_Loose)
TLS_LINE = "\ttls /certs/cert.pem /certs/key.pem\n"


def _caddyfile(path):
    compose = _load(path)
    return compose["configs"]["mcp_gateway_caddyfile"]["content"]


class GatewayTlsOverrideTest(unittest.TestCase):
    def test_override_caddyfile_is_base_plus_tls_line(self):
        base = _caddyfile("docker-compose.yml")
        tls = _caddyfile("docker-compose.tls.yml")
        self.assertEqual(tls.count(TLS_LINE), 1, "override must contain exactly one tls line")
        self.assertEqual(tls.replace(TLS_LINE, "", 1), base,
                         "override Caddyfile drifted from docker-compose.yml; re-copy the routes")

    def test_both_caddyfiles_disable_http3(self):
        for path in ("docker-compose.yml", "docker-compose.tls.yml"):
            self.assertIn("protocols h1 h2", _caddyfile(path), path)

    def test_override_publishes_only_the_tls_port(self):
        gateway = _load("docker-compose.tls.yml")["services"]["mcp-gateway"]
        self.assertEqual(gateway["ports"], ["127.0.0.2:443:8080"])

    def test_tls_line_sits_inside_the_site_block(self):
        lines = _caddyfile("docker-compose.tls.yml").splitlines()
        site = next(i for i, line in enumerate(lines) if line.startswith(":8080 {"))
        tls = next(i for i, line in enumerate(lines) if line.strip().startswith("tls /certs"))
        self.assertGreater(tls, site)

    def test_base_caddyfile_has_no_tls(self):
        self.assertNotIn("tls ", _caddyfile("docker-compose.yml"))

    def test_override_mounts_cert_and_key_read_only(self):
        gateway = _load("docker-compose.tls.yml")["services"]["mcp-gateway"]
        targets = {v["target"]: v for v in gateway["volumes"]}
        self.assertEqual(set(targets), {"/certs/cert.pem", "/certs/key.pem"})
        for vol in targets.values():
            self.assertTrue(vol["read_only"])
            self.assertIn("GATEWAY_TLS_", vol["source"])


if __name__ == "__main__":
    unittest.main()
