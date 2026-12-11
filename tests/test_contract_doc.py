"""The provider contract's role table mirrors the profiles (2026-08-24).

dvs-nav declared `raw` for a folder of rendered frames because the contract
listed no vocabulary — `raw` in the dvs profile means "a file of events, hand
it to a decoder" (open notes -1). The fix was a table in
docs/contracts/provider-declaration.md §5b; this test is what keeps it true:
a role added to a profile without a line in the table fails here, naming
the role."""
import re
from pathlib import Path

CONTRACT = Path(__file__).resolve().parents[1] / "docs" / "contracts" / \
    "provider-declaration.md"


def _role_section() -> str:
    text = CONTRACT.read_text(encoding="utf-8")
    start = text.index("### `role`")
    end = text.index("### `stems`", start)
    return text[start:end]


def test_every_profile_role_is_named_in_the_contract():
    import rsviewer.profiles  # noqa: F401  (registers every profile)
    from rsviewer.core.registry import PROFILES
    section = _role_section()
    missing = [(kind, role) for kind, prof in sorted(PROFILES.items())
               for role in prof.streams if f"`{role}`" not in section]
    assert not missing, f"roles with no line in the contract: {missing}"


def test_every_decoder_role_is_called_out_as_events():
    """The one thing the vocabulary MUST say: which role is not an image."""
    import rsviewer.profiles  # noqa: F401
    from rsviewer.core.registry import PROFILES
    section = _role_section()
    rows = [ln for ln in section.splitlines() if ln.startswith("| `")]
    for kind, prof in PROFILES.items():
        for role, sem in prof.streams.items():
            if sem.decoder is None:
                continue
            row = [r for r in rows if f"`{kind}`" in r and f"`{role}`" in r]
            assert row, f"decoder role {kind}/{role} has no table row"
            assert re.search(r"event", row[0], re.I), \
                f"row for {kind}/{role} does not say it expects events"
