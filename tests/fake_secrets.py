"""Fake secrets for tests, assembled at run time.

The repo's own secret scanner (`python -m nightshift check-secrets`) must stay clean, so no key-shaped literal may
appear in a source file, not even an obviously fake one. Each value is built from fragments here. None is a real credential.
"""

GROQ = "gsk" + "_" + "abcdefghijklmnopqrstuvwxyz123456"
OPENAI_STYLE = "sk" + "-proj-" + "abcdefghijklmnopqrstuvwx"
OPENAI_SHORT = "sk" + "-" + "abcdefghijklmnopqrstuvwx"
AWS = "AKIA" + "IOSFODNN7EXAMPLE"
GITHUB = "gh" + "p_" + "abcdefghijklmnopqrstuvwxyz0123456789"
SLACK = "xox" + "b-1234567890-abcdefghij"
JWT = "ey" + "JhbGciOiJIUzI1NiJ9." + "ey" + "JzdWIiOiIxMjM0NTY3ODkwIn0." + "dBjftJeZ4CVPmB92K27uhbUJU1p1r"
BEARER = "Authorization: Bearer " + "abcdefghijklmnopqrstuvwxyz012345"
PEM = "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIabc\ndef\n-----END RSA " + "PRIVATE KEY-----"
STRIPE_LINE = "STRIPE_SECRET" + "_KEY=" + "whsec_1234567890abcdef"
