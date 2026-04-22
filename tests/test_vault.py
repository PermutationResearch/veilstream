"""Vault state and key normalization."""

from __future__ import annotations

from veilstream.vault import VaultState, normalize_key


def test_normalize_key_casefolds_and_collapses_whitespace() -> None:
    k1 = normalize_key("private_person", "  Jordan   Reed  ")
    k2 = normalize_key("private_person", "jordan reed")
    assert k1 == k2


def test_normalize_key_separates_by_label() -> None:
    # Same string under different labels must not collide.
    k1 = normalize_key("private_person", "foo")
    k2 = normalize_key("private_email", "foo")
    assert k1 != k2


def test_vault_roundtrip() -> None:
    v = VaultState(session_id="s1")
    assert v.get_pseudonym("private_person", "Jordan Reed") is None
    v.remember("private_person", "Jordan Reed", "Alice Smith", reversible=True)
    assert v.get_pseudonym("private_person", "Jordan Reed") == "Alice Smith"
    # Case / whitespace variations still resolve to the same entry.
    assert v.get_pseudonym("private_person", "JORDAN REED") == "Alice Smith"
    assert v.get_pseudonym("private_person", "Jordan  Reed") == "Alice Smith"


def test_vault_reversible_only_in_pseudo_map() -> None:
    v = VaultState(session_id="s1")
    v.remember("secret", "sk_live_xyz", "[REDACTED_SECRET]", reversible=False)
    v.remember("private_person", "Jordan", "Alice", reversible=True)
    rev = v.reverse_map()
    assert rev == {"Alice": "Jordan"}
    assert "[REDACTED_SECRET]" not in rev


def test_vault_snapshot_shape() -> None:
    v = VaultState(session_id="s1")
    v.remember("private_person", "Jordan", "Alice", reversible=True)
    snap = v.snapshot()
    assert len(snap) == 1
    entry = next(iter(snap.values()))
    assert entry["label"] == "private_person"
    assert entry["real"] == "Jordan"
    assert entry["pseudonym"] == "Alice"


def test_vault_clear_wipes_everything() -> None:
    v = VaultState(session_id="s1")
    v.remember("private_person", "Jordan", "Alice", reversible=True)
    v.operator_state["__names__"] = {"Alice"}
    v.clear()
    assert v.real_to_entry == {}
    assert v.pseudo_to_real == {}
    assert v.operator_state == {}


def test_vault_update_overwrites_same_key() -> None:
    v = VaultState(session_id="s1")
    v.remember("private_person", "Jordan", "Alice", reversible=True)
    v.remember("private_person", "JORDAN", "Bob", reversible=True)
    # Second write overwrites (collides by design — normalized key).
    assert v.get_pseudonym("private_person", "Jordan") == "Bob"
