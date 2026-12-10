"""Demo Center behind AWS Verified Access with an OIDC trust provider (no AWS, Okta or network calls).

Tokens are signed here with a throwaway P-384 key in the format the AWS Verified Access user guide documents
(header alg ES384, kid, signer = instance ARN, exp; claims sub/email). The portal must accept only identities signed
for its own instance, bind each new workspace to the signed-in user, and never let another user open it, with or
without the access code."""
from __future__ import annotations

import base64
import json
import time
import unittest
from unittest import mock

try:
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    HAVE_JWT = True
except ImportError:  # pragma: no cover - the sso extra is not installed
    HAVE_JWT = False

import demo_sso
import test_access_codes as tac
from test_access_codes import call

ARN = "arn:aws:ec2:eu-north-1:123456789012:verified-access-instance/vai-0123456789abcdef0"
OTHER_ARN = "arn:aws:ec2:eu-north-1:123456789012:verified-access-instance/vai-0fedcba987654321f"
KID = "9b3c6c5e-1111-4222-8333-444455556666"


@unittest.skipUnless(HAVE_JWT, "PyJWT[crypto] (the sso extra) is not installed")
class Tokens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = ec.generate_private_key(ec.SECP384R1())
        cls.pem = cls.key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        cls.cfg = demo_sso.settings({"INFOBLOX_DEMO_AUTH": "verified-access", "INFOBLOX_DEMO_VA_INSTANCE_ARN": ARN,
                                     "INFOBLOX_DEMO_SSO_EMAIL_DOMAINS": "example.com", "INFOBLOX_DEMO_SSO_ADMINS": "admin@example.com"})

    def setUp(self):
        self.fetched = []
        p = mock.patch.object(demo_sso, "_public_key", lambda region, kid: self.fetched.append((region, kid)) or self.pem)
        p.start(); self.addCleanup(p.stop)

    @classmethod
    def token(cls, sub="okta-alice", email="alice@example.com", signer=ARN, kid=KID, exp=None, key=None):
        head = {"kid": kid, "signer": signer, "iss": "https://example.okta.com", "exp": exp or int(time.time()) + 120}
        claims = {"sub": sub, "email": email, "email_verified": True, "additional_user_context": {"sub": sub}}
        return jwt.encode(claims, key or cls.key, algorithm="ES384", headers=head)

    def test_valid_identity(self):
        who = demo_sso.verify(self.token(), self.cfg)
        self.assertEqual(who, {"sub": "okta-alice", "email": "alice@example.com", "admin": False})
        self.assertEqual(self.fetched, [("eu-north-1", KID)])
        self.assertTrue(demo_sso.verify(self.token(sub="okta-admin", email="Admin@Example.com"), self.cfg)["admin"])

    def test_refusals(self):
        other_key = ec.generate_private_key(ec.SECP384R1())
        cases = {
            "missing": "",
            "another instance": self.token(signer=OTHER_ARN),
            "wrong key": self.token(key=other_key),
            "expired": self.token(exp=int(time.time()) - 600),
            "other domain": self.token(email="mallory@elsewhere.org"),
            "no subject": self.token(sub=""),
            "garbage": "not.a.jwt",
        }
        for name, tok in cases.items():
            with self.assertRaises(demo_sso.Denied, msg=name):
                demo_sso.verify(tok, self.cfg)

    def test_tampered_claims_and_algorithm_are_refused(self):
        h, p, s = self.token().split(".")
        forged = base64.urlsafe_b64encode(json.dumps({"sub": "okta-admin", "email": "admin@example.com"}).encode()).decode().rstrip("=")
        with self.assertRaises(demo_sso.Denied):
            demo_sso.verify(f"{h}.{forged}.{s}", self.cfg)
        hs = jwt.encode({"sub": "x", "email": "x@example.com"}, "secret-not-real-0123456789abcdef", algorithm="HS256",
                        headers={"kid": KID, "signer": ARN})
        with self.assertRaisesRegex(demo_sso.Denied, "algorithm"):
            demo_sso.verify(hs, self.cfg)

    def test_key_id_cannot_steer_the_key_url(self):
        with self.assertRaisesRegex(demo_sso.Denied, "key ID"):
            demo_sso.verify(self.token(kid="../../evil.example.com/x"), self.cfg)
        self.assertEqual(self.fetched, [])

    def test_settings(self):
        self.assertIsNone(demo_sso.settings({}))
        for env in ({"INFOBLOX_DEMO_AUTH": "verified-access"}, {"INFOBLOX_DEMO_AUTH": "verified-access", "INFOBLOX_DEMO_VA_INSTANCE_ARN": "vai-123"},
                    {"INFOBLOX_DEMO_AUTH": "basic"}):
            with self.assertRaises(RuntimeError):
                demo_sso.settings(env)


@unittest.skipUnless(HAVE_JWT, "PyJWT[crypto] (the sso extra) is not installed")
class PortalWithSSO(tac.WorkspaceManager):
    """Reuses the access-code portal fixture; its own (non-SSO) tests are not re-run here."""
    def setUp(self):
        super().setUp()
        Tokens.setUpClass()
        self.wa.AUTH = Tokens.cfg
        p = mock.patch.object(demo_sso, "_public_key", lambda region, kid: Tokens.pem); p.start(); self.addCleanup(p.stop)

    def as_user(self, sub, email, **extra):
        return {demo_sso.HEADER: Tokens.token(sub=sub, email=email), **extra}

    def install_as(self, name, sub, email, code=None):
        h = self.as_user(sub, email, **({"X-Infoblox-Demo-Code": code} if code else {}))
        return call(self.base + "/api/workspaces/install", "POST", {"workspace": name, "customer": "ACME", "realm": "eu"}, h)

    def test_every_request_needs_a_signed_identity(self):
        for path in ("/", "/api/health", "/api/workspaces"):
            st, body = call(self.base + path)
            self.assertEqual(st, 401, path); self.assertTrue(body.get("sign_in"))
        st, health = call(self.base + "/api/health", headers=self.as_user("okta-alice", "alice@example.com"))
        self.assertEqual((st, health["auth"], health["user"]), (200, "verified-access", "alice@example.com"))

    def test_workspace_belongs_to_its_creator(self):
        st, body = self.install_as("alice", "okta-alice", "alice@example.com")
        self.assertEqual(st, 202); code = body["access_code"]
        self.assertEqual(self.dw.registered("alice")["owner_email"], "alice@example.com")
        alice = self.as_user("okta-alice", "alice@example.com")
        self.assertEqual(call(self.base + "/api/workspaces/alice/state", headers=alice)[0], 200)      # no code needed
        self.assertEqual([w["workspace"] for w in call(self.base + "/api/workspaces", headers=alice)[1]["workspaces"]], ["alice"])
        bob = self.as_user("okta-bob", "bob@example.com", **{"X-Infoblox-Demo-Code": code})
        self.assertEqual(call(self.base + "/api/workspaces/alice/state", headers=bob)[0], 403)        # even with the code
        self.assertEqual(call(self.base + "/api/workspaces/alice/run/deploy", "POST", {}, bob)[0], 403)
        self.assertEqual(self.install_as("alice", "okta-bob", "bob@example.com", code)[0], 403)
        self.assertEqual(call(self.base + "/api/workspaces", headers=bob)[1]["workspaces"], [])
        admin = self.as_user("okta-admin", "admin@example.com")
        self.assertEqual(call(self.base + "/api/workspaces/alice/state", headers=admin)[0], 200)

    def test_unowned_workspace_is_claimed_with_its_code_and_owner_survives_saves(self):
        self.make("legacy"); code = self.dw.issue_code("legacy")
        carol = self.as_user("okta-carol", "carol@example.com")
        self.assertEqual(call(self.base + "/api/workspaces/legacy/state", headers=carol)[0], 403)
        self.assertEqual(call(self.base + "/api/workspaces/legacy/state", headers={**carol, "X-Infoblox-Demo-Code": code})[0], 200)
        self.dw.save_registry(self.dw.record("legacy", "renamed", "eu"))
        self.assertEqual(self.dw.registered("legacy")["owner_sub"], "okta-carol")
        self.assertEqual(call(self.base + "/api/workspaces/legacy/state", headers=carol)[0], 200)
        self.dw.set_owner("legacy", None)                                              # demo-workspace clear-owner
        self.assertNotIn("owner_sub", self.dw.registered("legacy"))


for _n in [n for n in dir(tac.WorkspaceManager) if n.startswith("test_")]:
    setattr(PortalWithSSO, _n, None)


if __name__ == "__main__":
    unittest.main()
