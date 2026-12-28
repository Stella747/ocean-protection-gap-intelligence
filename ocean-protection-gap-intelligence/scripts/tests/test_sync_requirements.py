"""Property tests for scripts/sync_requirements.py (spec: requirements-sync-agent)."""
import json
import sys
from pathlib import Path

from hypothesis import given, settings, strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sync_requirements import (  # noqa: E402
    TIERS,
    Snapshot,
    extract_payload,
    parse_snapshot,
    snapshot_to_json,
)

# Text without surrogates; descriptions may contain any characters, including newlines and quotes.
_text = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), min_size=0, max_size=40)
_name = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=20)
_milestone = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=12).filter(
    lambda s: s.strip() != ""
)

_tier_body = st.dictionaries(_name, st.lists(_text, max_size=4), max_size=4)


@st.composite
def snapshots(draw):
    present = draw(st.lists(st.sampled_from(TIERS), min_size=1, max_size=4, unique=True))
    present.sort(key=TIERS.index)  # snapshot_to_json emits tiers in TIERS order
    tiers = {t: draw(_tier_body) for t in present}
    return Snapshot(milestone_date=draw(_milestone), tiers=tiers)


def _envelopes(payload: dict) -> list:
    text_item = {"type": "text", "text": json.dumps(payload)}
    return [
        payload,
        {"result": payload},
        {"result": {"structuredContent": payload}},
        {"result": {"content": [text_item]}},
        {"jsonrpc": "2.0", "id": 1, "result": {"content": [text_item], "isError": False}},
    ]


def _ordered(s: Snapshot):
    """Order-sensitive view: dict equality alone ignores key order."""
    return (
        s.milestone_date,
        [(t, [(c, list(d)) for c, d in cats.items()]) for t, cats in s.tiers.items()],
    )


# Feature: requirements-sync-agent, Property 1: Snapshot round trip preserves content and order
# **Validates: Requirements 2.3, 3.1, 3.4, 3.5, 3.6**
@settings(max_examples=100)
@given(snapshots())
def test_snapshot_round_trip_preserves_content_and_order(snap):
    payload = snapshot_to_json(snap)

    # Direct round trip, also through a real JSON serialisation (as read from file or wire).
    for data in (payload, json.loads(json.dumps(payload))):
        parsed = parse_snapshot(data)
        assert parsed == snap
        assert _ordered(parsed) == _ordered(snap)
        assert parsed.categories() == snap.categories()

    # Via every accepted envelope shape.
    for doc in _envelopes(payload):
        parsed = parse_snapshot(extract_payload(json.loads(json.dumps(doc))))
        assert parsed == snap
        assert _ordered(parsed) == _ordered(snap)


# --- Property 2: invalid structures are rejected -----------------------------------------------

import pytest  # noqa: E402

from sync_requirements import SyncError  # noqa: E402

_non_string = st.one_of(
    st.none(), st.booleans(), st.integers(), st.floats(allow_nan=False), st.lists(st.integers(), max_size=2),
    st.dictionaries(st.text(max_size=3), st.integers(), max_size=2),
)
_non_list = st.one_of(
    st.none(), st.booleans(), st.integers(), st.text(max_size=5),
    st.dictionaries(st.text(max_size=3), st.integers(), max_size=2),
)
_non_dict = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=5), st.lists(st.integers(), max_size=2))
_bad_item = st.one_of(
    _non_string,  # not an object at all (a list, number, ...)
    st.fixed_dictionaries({}),  # object without description
    st.fixed_dictionaries({"description": _non_string}),  # description is not a string
    st.fixed_dictionaries({"text": _text}),  # wrong key
)


@st.composite
def invalid_payloads(draw):
    """Return (payload, tokens): a structurally invalid payload and names the error must mention."""
    base = {
        "milestone_date": draw(_milestone),
        **{
            t: {c: [{"description": d} for d in descs] for c, descs in body.items()}
            for t in draw(st.lists(st.sampled_from(TIERS), min_size=1, max_size=4, unique=True))
            for body in [draw(st.dictionaries(_name, st.lists(_text, max_size=3), min_size=1, max_size=3))]
        },
    }
    present = [t for t in TIERS if t in base]
    kind = draw(st.sampled_from(
        ["missing_date", "bad_date", "blank_date", "no_tiers", "tier_not_object", "category_not_list", "bad_item"]
    ))
    if kind == "missing_date":
        del base["milestone_date"]
        return base, ["milestone_date"]
    if kind == "bad_date":
        base["milestone_date"] = draw(_non_string)
        return base, ["milestone_date"]
    if kind == "blank_date":
        base["milestone_date"] = draw(st.sampled_from(["", " ", "\t\n"]))
        return base, ["milestone_date"]
    if kind == "no_tiers":
        for t in present:
            del base[t]
        # Unknown tier names do not count as tiers.
        for extra in draw(st.lists(st.sampled_from(["bonus", "nice_to_have", "Must_Have", "tiers"]), max_size=2, unique=True)):
            base[extra] = {}
        return base, ["tiers"]
    tier = draw(st.sampled_from(present))
    if kind == "tier_not_object":
        base[tier] = draw(_non_dict)
        return base, [tier]
    cat = draw(st.sampled_from(list(base[tier])))
    if kind == "category_not_list":
        base[tier][cat] = draw(_non_list)
        return base, [tier, cat]
    # bad_item: replace one entry (or append one) in a category list with an invalid entry
    items = base[tier][cat]
    bad = draw(_bad_item)
    if items and draw(st.booleans()):
        items[draw(st.integers(min_value=0, max_value=len(items) - 1))] = bad
    else:
        items.append(bad)
    return base, [tier, cat]


# Feature: requirements-sync-agent, Property 2: Invalid structures are rejected
# **Validates: Requirements 3.2, 3.3**
@settings(max_examples=100)
@given(invalid_payloads())
def test_invalid_structures_are_rejected(case):
    payload, tokens = case

    # Directly, and wrapped in a JSON-RPC style envelope (the object is still found by extract_payload).
    for doc in (payload, {"result": payload}):
        with pytest.raises(SyncError) as exc_info:
            parse_snapshot(extract_payload(json.loads(json.dumps(doc))))
        message = str(exc_info.value)
        for token in tokens:
            assert token in message


# --- Property 3: slug is safe and idempotent ---------------------------------------------------

import re  # noqa: E402

from sync_requirements import slugify  # noqa: E402


# Feature: requirements-sync-agent, Property 3: Slug is safe and idempotent
# **Validates: Requirements 4.1, 4.5, 4.6**
@settings(max_examples=100)
@given(st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=60))
def test_slug_is_safe_and_idempotent(name):
    slug = slugify(name)

    # Only a-z, 0-9 and '-' (the empty slug is allowed; callers handle it).
    assert re.fullmatch(r"[a-z0-9-]*", slug)
    # No leading/trailing/repeated hyphens.
    assert not slug.startswith("-") and not slug.endswith("-") and "--" not in slug
    # Idempotent.
    assert slugify(slug) == slug


# --- Property 4: slug failures are reported ----------------------------------------------------

from sync_requirements import check_slugs  # noqa: E402

_ok_name = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 -", min_size=1, max_size=12).filter(
    lambda s: slugify(s) != ""
)
_empty_slug_name = st.text(alphabet=" -_!?.,;:#*\t\u00e9\u4e2d", max_size=8).filter(lambda s: slugify(s) == "")


@st.composite
def slug_failure_cases(draw):
    """Return (names, tokens): a category list that must fail, and text the error must mention."""
    base = draw(st.lists(_ok_name, max_size=4, unique_by=slugify))
    if draw(st.booleans()):
        bad = draw(_empty_slug_name)
        names = list(base)
        names.insert(draw(st.integers(min_value=0, max_value=len(names))), bad)
        return names, [f"'{bad}'"]
    # Collision: add a different spelling of an existing name that has the same slug.
    if not base:
        base = [draw(_ok_name)]
    original = draw(st.sampled_from(base))
    variants = [
        v for v in (original.upper(), original + " ", " " + original, original + "-", original.replace(" ", "--"))
        if v != original and slugify(v) == slugify(original)
    ]
    variant = draw(st.sampled_from(variants))
    names = list(base)
    names.insert(draw(st.integers(min_value=names.index(original) + 1, max_value=len(names))), variant)
    return names, [f"'{original}'", f"'{variant}'", f"'{slugify(original)}'"]


# Feature: requirements-sync-agent, Property 4: Slug failures are reported
# **Validates: Requirements 4.3, 4.4**
@settings(max_examples=100)
@given(slug_failure_cases())
def test_slug_failures_are_reported(case):
    names, tokens = case
    with pytest.raises(SyncError) as exc_info:
        check_slugs(names)
    message = str(exc_info.value)
    for token in tokens[: 1 if len(tokens) == 1 else 3]:
        assert token in message


@settings(max_examples=100)
@given(st.lists(_ok_name, max_size=5, unique_by=slugify))
def test_distinct_slugs_are_accepted(names):
    assert check_slugs(names) == {n: slugify(n) for n in names}


# --- Property 6: normalization is invariant to formatting --------------------------------------

from sync_requirements import normalize  # noqa: E402

_word = st.text(alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'\".,;:()", min_size=1, max_size=10)
_words = st.lists(_word, min_size=1, max_size=8)
_ws_run = st.sampled_from([" ", "  ", "\t", " \n", "\n", "\n  ", " \r\n "])
_line_marker = st.sampled_from(["", "- ", "* ", "+ ", "> ", ">> ", "1. ", "  - "])
_emphasis = st.sampled_from(["", "*", "**", "_", "`"])


@st.composite
def formatting_cases(draw):
    """Return (words, reformatted): the same words laid out with different formatting."""
    words = draw(_words)
    parts = []
    for i, w in enumerate(words):
        w = draw(st.sampled_from([w, w.upper(), w.lower(), w.swapcase()]))
        if draw(st.booleans()):  # curly quotes instead of straight ones
            w = w.replace("'", "\u2019").replace('"', "\u201c")
        e = draw(_emphasis)
        parts.append(f"{e}{w}{e}")
        if i < len(words) - 1:
            sep = draw(_ws_run)
            parts.append(sep + (draw(_line_marker) if "\n" in sep else ""))
    return words, "".join(parts)


# Feature: requirements-sync-agent, Property 6: Normalization is invariant to formatting
# **Validates: Requirements 5.12**
@settings(max_examples=100)
@given(formatting_cases(), st.lists(_word, max_size=4), st.lists(_word, max_size=4))
def test_normalization_is_invariant_to_formatting(case, before, after):
    words, reformatted = case
    plain = " ".join(words)

    # Same text, different formatting, normalizes to the same string.
    assert normalize(reformatted) == normalize(plain)

    # So the criterion stays contained when embedded in a reformatted document.
    doc = " ".join(before) + "\n\n> " + reformatted + "\n- " + " ".join(after)
    assert normalize(plain) in normalize(doc)


# --- Property 5: classification matches folder membership --------------------------------------

import tempfile  # noqa: E402

from sync_requirements import diff_snapshot, scan_specs  # noqa: E402

# Windows reserved device names cannot be folder names.
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)$")
_cat_name = st.text(alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 -", min_size=1, max_size=12).filter(
    lambda s: slugify(s) != "" and not _RESERVED.match(slugify(s))
)
_folder_name = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789-", min_size=1, max_size=12).filter(
    lambda s: not _RESERVED.match(s)
)


@st.composite
def classification_cases(draw):
    """Return (snapshot, folders): a snapshot with distinct slugs and a set of folder names."""
    names = draw(st.lists(_cat_name, min_size=1, max_size=5, unique_by=slugify))
    tiers = {}
    for tier in draw(st.lists(st.sampled_from(TIERS), min_size=1, max_size=4, unique=True)):
        tiers[tier] = {}
    for name in names:  # every category appears in at least one tier
        tier = draw(st.sampled_from(list(tiers)))
        tiers[tier][name] = draw(st.lists(_text, max_size=3))
    tiers = {t: tiers[t] for t in TIERS if t in tiers}
    snap = Snapshot(milestone_date="2026-11-14", tiers=tiers)
    slugs = [slugify(n) for n in names]
    with_slug = draw(st.lists(st.sampled_from(slugs), unique=True))
    extras = draw(st.lists(_folder_name, max_size=4, unique=True))
    folders = sorted(set(with_slug) | set(extras))
    return snap, folders


# Feature: requirements-sync-agent, Property 5: Classification matches folder membership
# **Validates: Requirements 5.2, 5.3, 5.7**
@settings(max_examples=100, deadline=None)
@given(classification_cases())
def test_classification_matches_folder_membership(case):
    snap, folders = case
    with tempfile.TemporaryDirectory() as tmp:
        specs_dir = Path(tmp)
        for f in folders:
            (specs_dir / f).mkdir()  # no requirements.md, no category-map.json
        diff = diff_snapshot(snap, scan_specs(specs_dir))

    slugs = {c: slugify(c) for c in snap.categories()}
    assert [c.category for c in diff.categories] == snap.categories()
    for c in diff.categories:
        assert c.slug == slugs[c.category]
        assert c.status == ("EXISTING" if slugs[c.category] in folders else "NEW")
    expected_unmatched = sorted(f for f in folders if f not in set(slugs.values()))
    assert diff.unmatched_specs == expected_unmatched


# --- Property 7: missing criteria equal the uncontained criteria -------------------------------

_crit_text = st.lists(_word, min_size=1, max_size=6).map(" ".join)


def _reformat(text: str, style: str) -> str:
    """Lay the same criterion out differently; normalize() must see the same text."""
    if style == "upper":
        return text.upper()
    if style == "wrapped":
        return "\n> ".join(text.split(" "))
    if style == "emphasis":
        return f"**{text}**"
    if style == "bullet":
        return "- " + text.replace(" ", "\n  ")
    return text


@st.composite
def missing_cases(draw):
    """Return (snapshot, doc): doc is None (no requirements.md) or text holding a random subset."""
    # Distinct texts; containment between them is allowed because the expected value is
    # computed from the normalized document, not from which criteria were written into it.
    tiers = {}
    for tier in draw(st.lists(st.sampled_from(TIERS), min_size=1, max_size=4, unique=True)):
        tiers[tier] = {"Map visibility": draw(st.lists(_crit_text, max_size=4))}
    tiers = {t: tiers[t] for t in TIERS if t in tiers}
    snap = Snapshot(milestone_date="2026-11-14", tiers=tiers)
    crit = [d for _, d in snap.criteria("Map visibility")]
    if draw(st.booleans()) and not crit:
        return snap, None
    if draw(st.integers(min_value=0, max_value=4)) == 0:
        return snap, None
    chosen = [c for c in crit if draw(st.booleans())]
    parts = [draw(_text).replace("\r", " ")]
    for c in chosen:
        parts.append(_reformat(c, draw(st.sampled_from(["plain", "upper", "wrapped", "emphasis", "bullet"]))))
        parts.append(draw(_text).replace("\r", " "))
    return snap, "\n\n".join(parts)


# Feature: requirements-sync-agent, Property 7: Missing criteria equal the uncontained criteria
# **Validates: Requirements 5.4, 5.5**
@settings(max_examples=100, deadline=None)
@given(missing_cases())
def test_missing_criteria_equal_the_uncontained_criteria(case):
    snap, doc = case
    crit = snap.criteria("Map visibility")

    with tempfile.TemporaryDirectory() as tmp:
        specs_dir = Path(tmp)
        folder = specs_dir / "map-visibility"  # EXISTING by slug
        folder.mkdir()
        if doc is not None:
            (folder / "requirements.md").write_text(doc, encoding="utf-8")
        diff = diff_snapshot(snap, scan_specs(specs_dir))

    (cat,) = diff.categories
    assert cat.status == "EXISTING"

    if doc is None:
        expected = [(t, d) for t, d in crit]  # absent file: every criterion is missing
    else:
        ndoc = normalize(doc)
        expected = [(t, d) for t, d in crit if normalize(d) not in ndoc]

    actual = [(t, d) for t in TIERS for d in cat.missing.get(t, [])]
    assert actual == expected


# --- Property 8: milestone change is reported exactly when dates differ ------------------------

from sync_requirements import extract_milestone, render_report  # noqa: E402

_iso_date = st.builds(
    lambda y, m, d: f"{y:04d}-{m:02d}-{d:02d}",
    st.integers(min_value=2000, max_value=2099),
    st.integers(min_value=1, max_value=12),
    st.integers(min_value=1, max_value=28),
)
# Noise without digits, so the first YYYY-MM-DD in the document is the one we place.
_noise = st.text(alphabet="abcdefghijklmnopqrstuvwxyz .,*#-\n", max_size=30)


@st.composite
def milestone_cases(draw):
    """Return (snapshot, doc, recorded): doc records `recorded` (or no date when None)."""
    server = draw(_iso_date)
    snap = Snapshot(milestone_date=server, tiers={"must_have": {"Map visibility": []}})
    # Bias towards equal dates so both branches are exercised.
    recorded = draw(st.one_of(st.just(server), _iso_date, st.none()))
    if recorded is None:
        return snap, "Introduction " + draw(_noise), None
    doc = f"{draw(_noise)} **{recorded}** {draw(_noise)}"
    if draw(st.booleans()):  # a later date must be ignored (first date wins)
        doc += f" {draw(_iso_date)}"
    return snap, doc, recorded


# Feature: requirements-sync-agent, Property 8: Milestone change is reported exactly when dates differ
# **Validates: Requirements 5.6**
@settings(max_examples=100, deadline=None)
@given(milestone_cases())
def test_milestone_change_is_reported_exactly_when_dates_differ(case):
    snap, doc, recorded = case
    assert extract_milestone(doc) == recorded

    with tempfile.TemporaryDirectory() as tmp:
        specs_dir = Path(tmp)
        folder = specs_dir / "map-visibility"  # EXISTING by slug
        folder.mkdir()
        (folder / "requirements.md").write_text(doc, encoding="utf-8")
        diff = diff_snapshot(snap, scan_specs(specs_dir))
        report = render_report(diff)

    (cat,) = diff.categories
    assert cat.status == "EXISTING"

    if recorded is None:
        # No date recorded: no MILESTONE_CHANGED, and the date is noted as not found.
        assert cat.milestone_changes == ()
        assert cat.dates_not_found == ("map-visibility",)
        assert "MILESTONE_CHANGED" not in report
    elif recorded == snap.milestone_date:
        assert cat.milestone_changes == ()
        assert cat.dates_not_found == ()
        assert "MILESTONE_CHANGED" not in report
    else:
        assert cat.milestone_changes == (("map-visibility", recorded, snap.milestone_date),)
        assert cat.dates_not_found == ()
        assert f"MILESTONE_CHANGED (map-visibility): {recorded} -> {snap.milestone_date}" in report


# --- Property 9: diff and report are deterministic ---------------------------------------------
@st.composite
def determinism_cases(draw):
    """Return (snapshot, folder docs, creation order A, creation order B)."""
    snap, folders = draw(classification_cases())
    docs = {}
    for f in folders:
        kind = draw(st.sampled_from(["none", "empty", "partial"]))
        if kind == "none":
            docs[f] = None
        elif kind == "empty":
            docs[f] = ""
        else:
            crit = [d for c in snap.categories() for _, d in snap.criteria(c)]
            chosen = [c for c in crit if draw(st.booleans())]
            docs[f] = "Milestone **2026-01-01**\n\n" + "\n\n".join(chosen)
    order_a = draw(st.permutations(folders))
    order_b = draw(st.permutations(folders))
    return snap, docs, list(order_a), list(order_b)


def _build_specs(root: Path, docs: dict, order: list) -> None:
    for f in order:
        (root / f).mkdir()
        if docs[f] is not None:
            (root / f / "requirements.md").write_text(docs[f], encoding="utf-8")


def _run(snap, docs, order):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _build_specs(root, docs, order)
        specs = scan_specs(root)
        diff = diff_snapshot(snap, specs)
        diff2 = diff_snapshot(snap, scan_specs(root))  # repeated run on the same folders
        return diff, diff2, render_report(diff), render_report(diff2)


# Feature: requirements-sync-agent, Property 9: Diff and report are deterministic
# **Validates: Requirements 5.8, 5.11**
@settings(max_examples=100, deadline=None)
@given(determinism_cases())
def test_diff_and_report_are_deterministic(case):
    snap, docs, order_a, order_b = case
    diff_a, diff_a2, report_a, report_a2 = _run(snap, docs, order_a)
    diff_b, _, report_b, _ = _run(snap, docs, order_b)
    # Repeated runs and different folder creation orders give identical results.
    assert diff_a == diff_a2 and report_a == report_a2
    assert diff_a == diff_b and report_a == report_b
    # Categories are in server order.
    assert [c.category for c in diff_a.categories] == snap.categories()
    headers = [ln for ln in report_a.splitlines() if ln.startswith("[")]
    assert [h.split("] ", 1)[1].split(" (")[0] for h in headers] == snap.categories()
    # Missing criteria are listed grouped by tier, in TIERS order, within each category.
    chunks = []  # per category: tiers of its MISSING_FROM_SPEC lines
    for ln in report_a.splitlines():
        if ln.startswith("["):
            chunks.append([])
        elif ln.startswith("  MISSING_FROM_SPEC ("):
            chunks[-1].append(ln.split("(", 1)[1].split(")", 1)[0])
    for c, seen in zip(diff_a.categories, chunks):
        assert seen == [t for t in TIERS for _ in c.missing.get(t, [])]


# --- Task 5.6: example test on a copy of the real map-visibility/requirements.md -----------------
# Validates: Requirements 5.4, 5.6, 5.9, 5.10

import shutil  # noqa: E402

from sync_requirements import MATCHING_LIMITS  # noqa: E402

_SOLUTION_ROOT = Path(__file__).resolve().parents[2]
# Frozen copy of map-visibility/requirements.md as it was for the 2026-11-07 milestone (task 5.6
# was written against that version). The live spec moves on with the server; see the
# guard test test_live_map_visibility_spec_matches_current_server below.
_REAL_MAP_VISIBILITY = Path(__file__).resolve().parent / "fixtures" / "map-visibility_requirements_2026-11-07.md"
_LIVE_MAP_VISIBILITY = _SOLUTION_ROOT / ".kiro" / "specs" / "map-visibility" / "requirements.md"
_FIXTURE_CURRENT = Path(__file__).resolve().parent / "fixtures" / "current_requirements.json"
_FIXTURE_1114 = Path(__file__).resolve().parent / "fixtures" / "current_requirements_2026-11-14.json"


def _intro_criteria(text: str) -> list:
    """Criteria listed verbatim in the Introduction's numbered list (wrapped lines joined)."""
    block = re.search(r"\(verbatim\):\n\n(.*?)\n\n", text, re.DOTALL)
    assert block, "map-visibility/requirements.md no longer has the verbatim criteria list"
    items = re.split(r"(?m)^\d+\.\s+", block.group(1))
    return [" ".join(i.split()) for i in items if i.strip()]


def test_map_visibility_copy_reports_milestone_change_and_one_missing_criterion(tmp_path):
    # Read the real file only; work on a copy in a temp specs directory.
    assert _REAL_MAP_VISIBILITY.is_file()
    specs_dir = tmp_path / "specs"
    (specs_dir / "map-visibility").mkdir(parents=True)
    copy = specs_dir / "map-visibility" / "requirements.md"
    shutil.copyfile(_REAL_MAP_VISIBILITY, copy)
    spec_text = copy.read_text(encoding="utf-8")
    recorded = extract_milestone(spec_text)
    assert recorded == "2026-11-07", f"real spec now records {recorded}; task expected 2026-11-07"

    # Criteria 1 and 2 come from the spec copy itself, so they match by construction;
    # the third is the server's added criterion from the saved 2026-11-14 fixture.
    server = json.loads(_FIXTURE_1114.read_text(encoding="utf-8"))
    server_crit = [c["description"] for c in server["must_have"]["Map visibility"]]
    assert server["milestone_date"] == "2026-11-14" and len(server_crit) == 3
    existing = _intro_criteria(spec_text)
    assert len(existing) == 2, f"spec now lists {len(existing)} criteria, expected 2"
    third = server_crit[2]
    snap = parse_snapshot({
        "milestone_date": "2026-11-14",
        "must_have": {"Map visibility": [{"description": d} for d in existing + [third]]},
    })

    diff = diff_snapshot(snap, scan_specs(specs_dir))
    (cat,) = diff.categories
    assert cat.status == "EXISTING"
    assert cat.milestone_changes == (("map-visibility", recorded, "2026-11-14"),)
    assert cat.missing == {"must_have": [third]}

    report = render_report(diff)
    assert "MILESTONE_CHANGED (map-visibility): 2026-11-07 -> 2026-11-14" in report
    assert report.count("MISSING_FROM_SPEC") == 1
    assert f"MISSING_FROM_SPEC (must_have): {third}" in report
    assert MATCHING_LIMITS in report
    assert "Existing specs match the server." not in report

    # Mismatch note (not a failure): the saved fixture's criterion 2 has extra text the spec lacks.
    # Informational only; the 5.6 expectation above is derived from the spec copy.


def test_map_visibility_copy_matches_snapshot_built_from_same_file(tmp_path):
    specs_dir = tmp_path / "specs"
    (specs_dir / "map-visibility").mkdir(parents=True)
    copy = specs_dir / "map-visibility" / "requirements.md"
    shutil.copyfile(_REAL_MAP_VISIBILITY, copy)
    spec_text = copy.read_text(encoding="utf-8")
    snap = parse_snapshot({
        "milestone_date": extract_milestone(spec_text),
        "must_have": {"Map visibility": [{"description": d} for d in _intro_criteria(spec_text)]},
    })

    report = render_report(diff_snapshot(snap, scan_specs(specs_dir)))
    assert "Existing specs match the server." in report
    assert "MISSING_FROM_SPEC" not in report and "MILESTONE_CHANGED" not in report
    assert MATCHING_LIMITS in report



def test_live_map_visibility_spec_matches_current_server(tmp_path):
    """Guard: the live spec records the current milestone and quotes every criterion it covers.

    Map visibility criterion 3 is covered by map-layers-and-gaps (category-map.json), so the
    check runs over both folders, as the sync script does.
    """
    specs_dir = tmp_path / "specs"
    for folder in ("map-visibility", "map-layers-and-gaps"):
        (specs_dir / folder).mkdir(parents=True)
        shutil.copyfile(_SOLUTION_ROOT / ".kiro" / "specs" / folder / "requirements.md",
                        specs_dir / folder / "requirements.md")
    shutil.copyfile(_SOLUTION_ROOT / ".kiro" / "specs" / "category-map.json", specs_dir / "category-map.json")
    full = parse_snapshot(extract_payload(json.loads(_FIXTURE_CURRENT.read_text(encoding="utf-8"))))
    snap = parse_snapshot({
        "milestone_date": full.milestone_date,
        "must_have": {"Map visibility": [{"description": d} for _, d in full.criteria("Map visibility")]},
    })
    (cat,) = diff_snapshot(snap, scan_specs(specs_dir)).categories
    assert cat.status == "EXISTING"
    assert cat.missing == {}, f"criteria not quoted in the spec: {cat.missing}"
    assert all(new == old for _, old, new in cat.milestone_changes), cat.milestone_changes
    assert extract_milestone(_LIVE_MAP_VISIBILITY.read_text(encoding="utf-8")) == full.milestone_date
# --- Property 13: skeleton structure is complete -----------------------------------------------

from sync_requirements import render_skeleton  # noqa: E402

# Single-line text so that heading/line counts are not confused by embedded newlines.
_sk_text = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 .,;:()'-", min_size=1, max_size=30)
_sk_cat = st.text(alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ", min_size=1, max_size=12).filter(
    lambda s: s.strip() != "" and s == s.strip()
)


@st.composite
def skeleton_cases(draw):
    """Return (category, snapshot): the category has at least one criterion in some tier."""
    cats = draw(st.lists(_sk_cat, min_size=1, max_size=4, unique=True))
    tiers = {}
    for t in TIERS:
        body = {}
        for c in cats:
            items = draw(st.lists(_sk_text, max_size=3))
            if items:
                body[c] = items
        if body:
            tiers[t] = body
    category = draw(st.sampled_from(cats))
    if not any(category in b for b in tiers.values()):
        tiers.setdefault("must_have", {})[category] = [draw(_sk_text)]
    return category, Snapshot(milestone_date=draw(_milestone).strip() or "2026-11-14", tiers=tiers)


# Feature: requirements-sync-agent, Property 13: Skeleton structure is complete
# **Validates: Requirements 7.1, 7.2, 7.3, 7.4, 7.5, 7.7**
@settings(max_examples=100, deadline=None)
@given(skeleton_cases())
def test_skeleton_structure_is_complete(case):
    category, snap = case
    text = render_skeleton(category, snap)
    lines = text.split("\n")
    expected = snap.criteria(category)

    # 7.1 title
    assert lines[0] == f"# Requirements - {category}"

    # 7.2 introduction names the category and milestone date
    intro = text.split("## Introduction", 1)[1].split("## Requirements", 1)[0]
    assert snap.milestone_date in intro and category in intro

    # 7.3, 7.4 one numbered heading, verbatim Source line and TODO marker per criterion
    headings = [ln for ln in lines if ln.startswith("### ")]
    assert headings == [
        f"### Requirement {n} - Criterion {k} ({tier})"
        for n, (k, tier) in enumerate(
            ((sum(1 for t, _ in expected[:i] if t == tier) + 1, tier) for i, (tier, _) in enumerate(expected)),
            start=1,
        )
    ]
    sources = [ln for ln in lines if ln.startswith("Source: ")]
    assert len(sources) == len(expected)
    for src, (tier, desc) in zip(sources, expected):
        assert src.endswith(f'(verbatim) - "{desc}"') and f", {tier} (" in src
    assert sum(1 for ln in lines if ln == "TODO(kiro): author acceptance criteria") == len(expected)

    # 7.5 out-of-scope section names every other category and not the category itself as "other"
    oos = text.split("## Out of scope", 1)[1]
    others = [c for c in snap.categories() if c != category]
    for c in others:
        assert c in oos
    if not others:
        assert "none" in oos

    # 7.7 only requirements content: exactly the three expected sections, nothing design/tasks-like
    assert [ln for ln in lines if ln.startswith("## ")] == ["## Introduction", "## Requirements", "## Out of scope"]


# --- Property 14: skeleton preserves criterion text --------------------------------------------

# Arbitrary text: quotes, unicode, markdown characters and embedded newlines (design.md: the
# description is inserted as-is between the quotes of the Source line, with no wrapping).
_fidelity_text = st.one_of(
    st.text(alphabet=st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=60),
    st.text(alphabet="\"'`*_#>-[]()|\\\n\u201c\u201d\u00e9\u4e2d\U0001F988 abc", min_size=1, max_size=40),
)


@st.composite
def fidelity_cases(draw):
    """Return (category, snapshot, descriptions in TIERS order) for one category."""
    descs = {t: draw(st.lists(_fidelity_text, max_size=3)) for t in TIERS}
    if not any(descs.values()):
        descs["must_have"] = [draw(_fidelity_text)]
    tiers = {t: {"Map visibility": d} for t, d in descs.items() if d}
    snap = Snapshot(milestone_date="2026-11-14", tiers=tiers)
    return "Map visibility", snap, [d for t in TIERS for d in descs[t]]


# Feature: requirements-sync-agent, Property 14: Skeleton preserves criterion text
# **Validates: Requirements 7.8**
@settings(max_examples=100, deadline=None)
@given(fidelity_cases())
def test_skeleton_preserves_criterion_text(case):
    category, snap, descs = case
    text = render_skeleton(category, snap)

    # Every description appears verbatim (unchanged, untruncated) in its Source line, in order.
    pos = 0
    for desc in descs:
        needle = f'(verbatim) - "{desc}"\n\nTODO(kiro)'
        idx = text.find(needle, pos)
        assert idx != -1, f"description not preserved verbatim: {desc!r}"
        pos = idx + len(needle)

    # Extracted verbatim text has the same Normalized_Text as the input.
    extracted = re.findall(r'\(verbatim\) - "(.*?)"\n\nTODO\(kiro\)', text, re.DOTALL)
    assert len(extracted) == len(descs)
    for got, want in zip(extracted, descs):
        assert got == want
        assert normalize(got) == normalize(want)


# --- Property 15: skeleton is consistent with the diff -----------------------------------------

import dataclasses  # noqa: E402

from hypothesis import assume  # noqa: E402

from sync_requirements import check_slugs  # noqa: E402


@st.composite
def consistency_cases(draw):
    """Return (category, snapshot) with an ISO milestone date and distinct, non-empty slugs."""
    category, snap = draw(skeleton_cases())
    try:
        slugs = check_slugs(snap.categories())
    except SyncError:
        assume(False)
    # Windows reserved device names cannot be folder names.
    assume(not _RESERVED.match(slugs[category]))
    return category, dataclasses.replace(snap, milestone_date=draw(_iso_date))


# Feature: requirements-sync-agent, Property 15: Skeleton is consistent with the diff
# **Validates: Requirements 7.9**
@settings(max_examples=100, deadline=None)
@given(consistency_cases())
def test_skeleton_is_consistent_with_the_diff(case):
    category, snap = case
    with tempfile.TemporaryDirectory() as tmp:
        specs_dir = Path(tmp)
        folder = specs_dir / slugify(category)
        folder.mkdir()
        (folder / "requirements.md").write_text(render_skeleton(category, snap), encoding="utf-8")

        diff = diff_snapshot(snap, scan_specs(specs_dir))

    entry = next(c for c in diff.categories if c.category == category)
    assert entry.status == "EXISTING"
    assert entry.missing == {}
    assert entry.milestone_changes == ()
    assert entry.dates_not_found == ()
    report = render_report(diff)
    assert f"MISSING_FROM_SPEC" not in report.split(f"[EXISTING] {category}", 1)[1].split("\n[", 1)[0]
    assert "MILESTONE_CHANGED" not in report


# --- Property 10: dry run writes nothing -------------------------------------------------------

import contextlib  # noqa: E402
import io  # noqa: E402

from sync_requirements import main  # noqa: E402

_extra_file_name = st.sampled_from(["notes.txt", "design.md", "tasks.md", "data.bin", ".config"])


@st.composite
def dry_run_cases(draw):
    """Return (snapshot, folders, docs, extra files): a specs directory with random content."""
    snap, folders = draw(classification_cases())
    docs = {f: draw(st.one_of(st.none(), _text.map(lambda s: s.replace("\r", " ")))) for f in folders}
    extras = {}  # (folder or None, file name) -> bytes
    for _ in range(draw(st.integers(min_value=0, max_value=4))):
        folder = draw(st.sampled_from([None] + folders)) if folders else None
        extras[(folder, draw(_extra_file_name))] = draw(st.binary(max_size=40))
    return snap, folders, docs, extras


def _tree(root: Path) -> dict:
    """Relative path -> file bytes (None for directories), for every entry below root."""
    return {
        p.relative_to(root).as_posix(): (p.read_bytes() if p.is_file() else None)
        for p in sorted(root.rglob("*"))
    }


# Feature: requirements-sync-agent, Property 10: Dry run writes nothing
# **Validates: Requirements 6.1, 6.2**
@settings(max_examples=100, deadline=None)
@given(dry_run_cases(), st.booleans())
def test_dry_run_writes_nothing(case, explicit_flag):
    snap, folders, docs, extras = case
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as snap_tmp:
        specs_dir = Path(tmp)
        for f in folders:
            (specs_dir / f).mkdir()
            if docs[f] is not None:
                (specs_dir / f / "requirements.md").write_text(docs[f], encoding="utf-8")
        for (folder, name), data in extras.items():
            target = (specs_dir / folder / name) if folder else (specs_dir / name)
            target.write_bytes(data)
        snap_file = Path(snap_tmp) / "snapshot.json"
        snap_file.write_text(json.dumps(snapshot_to_json(snap)), encoding="utf-8")

        before = _tree(specs_dir)
        argv = ["--from-file", str(snap_file), "--specs-dir", str(specs_dir)]
        if explicit_flag:
            argv.append("--dry-run")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        after = _tree(specs_dir)

    assert code == 0, err.getvalue()
    assert after == before
    assert out.getvalue().startswith("Requirements sync report")


# --- Property 11: write creates only skeletons for new categories ------------------------------

from sync_requirements import write_skeletons  # noqa: E402


# Feature: requirements-sync-agent, Property 11: Write creates only skeletons for new categories and never touches existing files
# **Validates: Requirements 6.3, 6.4, 6.5, 6.6, 6.7, 6.8**
@settings(max_examples=100, deadline=None)
@given(dry_run_cases(), st.booleans())
def test_write_creates_only_skeletons_for_new_categories(case, race):
    snap, folders, docs, extras = case
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as snap_tmp:
        specs_dir = Path(tmp)
        for f in folders:
            (specs_dir / f).mkdir()
            if docs[f] is not None:
                (specs_dir / f / "requirements.md").write_text(docs[f], encoding="utf-8")
        for (folder, name), data in extras.items():
            target = (specs_dir / folder / name) if folder else (specs_dir / name)
            target.write_bytes(data)

        before = _tree(specs_dir)
        diff = diff_snapshot(snap, scan_specs(specs_dir))
        new = [c for c in diff.categories if c.status == "NEW"]
        # Independent of the diff: a NEW category has no folder named by its slug.
        assert all(c.slug not in folders for c in new)
        skeletons = {c.slug: render_skeleton(c.category, snap) for c in new}

        if race and new:
            # A requirements.md appears in a NEW-classified folder after the scan: never overwritten.
            raced = new[0]
            (specs_dir / raced.slug).mkdir()
            (specs_dir / raced.slug / "requirements.md").write_bytes(b"keep me \xff\r\n")
            before = _tree(specs_dir)
            results = write_skeletons(diff, snap, specs_dir)
            assert [(r.category, r.action) for r in results] == [
                (c.category, "skipped_exists" if c is raced else "created") for c in new
            ]
            skeletons.pop(raced.slug)
        else:
            snap_file = Path(snap_tmp) / "snapshot.json"
            snap_file.write_text(json.dumps(snapshot_to_json(snap)), encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(["--from-file", str(snap_file), "--specs-dir", str(specs_dir), "--write"])
            assert code == 0, err.getvalue()
        after = _tree(specs_dir)

    # Only new paths: <slug>/requirements.md (plus its folder) for NEW categories, with skeleton content.
    added = set(after) - set(before)
    expected_added = set()
    for slug in skeletons:
        expected_added.add(slug) if slug not in before else None
        expected_added.add(f"{slug}/requirements.md")
    assert added == expected_added
    for slug, text in skeletons.items():
        assert after[f"{slug}/requirements.md"] == text.encode("utf-8")
    # Pre-existing entries are unchanged (bytes identical); nothing removed.
    for path, data in before.items():
        assert after[path] == data
    # EXISTING (and other non-NEW) categories get nothing new.
    for c in diff.categories:
        if c.status != "NEW":
            assert not any(p == c.slug or p.startswith(c.slug + "/") for p in added)


# --- Property 12: write is idempotent ----------------------------------------------------------


# Feature: requirements-sync-agent, Property 12: Write is idempotent
# **Validates: Requirements 6.10**
@settings(max_examples=100, deadline=None)
@given(dry_run_cases())
def test_write_is_idempotent(case):
    snap, folders, docs, extras = case
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as snap_tmp:
        specs_dir = Path(tmp)
        for f in folders:
            (specs_dir / f).mkdir()
            if docs[f] is not None:
                (specs_dir / f / "requirements.md").write_text(docs[f], encoding="utf-8")
        for (folder, name), data in extras.items():
            target = (specs_dir / folder / name) if folder else (specs_dir / name)
            target.write_bytes(data)
        snap_file = Path(snap_tmp) / "snapshot.json"
        snap_file.write_text(json.dumps(snapshot_to_json(snap)), encoding="utf-8")
        argv = ["--from-file", str(snap_file), "--specs-dir", str(specs_dir), "--write"]

        codes, trees = [], []
        for _ in range(2):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                codes.append(main(argv))
            assert codes[-1] == 0, err.getvalue()
            trees.append(_tree(specs_dir))

    assert codes == [0, 0]
    # Second run creates nothing: same paths and identical bytes.
    assert trees[1] == trees[0]


# --- Unit test: a failing write (Requirement 6.9) ----------------------------------------------

def test_failing_write_names_path_and_reason_and_keeps_earlier_skeletons(tmp_path):
    snap = Snapshot(
        milestone_date="2026-11-14",
        tiers={"must_have": {"Alpha": ["first"], "Beta": ["second"], "Gamma": ["third"]}},
    )
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir()
    # A plain file already has Beta's folder name, so its skeleton cannot be created.
    blocker = specs_dir / "beta"
    blocker.write_text("not a folder", encoding="utf-8")

    diff = diff_snapshot(snap, {})  # no folder scanned: all three categories are NEW
    with pytest.raises(SyncError) as exc_info:
        write_skeletons(diff, snap, specs_dir)

    message = str(exc_info.value)
    assert str(specs_dir / "beta" / "requirements.md") in message  # the path
    assert "not a folder" in message  # the reason

    # Alpha was written before the failure and stays on disk; Gamma was never reached.
    assert (specs_dir / "alpha" / "requirements.md").read_text(encoding="utf-8") == render_skeleton("Alpha", snap)
    assert not (specs_dir / "gamma").exists()
    assert blocker.read_text(encoding="utf-8") == "not a folder"


# --- Property 17: region parsing ---------------------------------------------------------------

from sync_requirements import parse_region  # noqa: E402

_dns_label = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=20)
_region = st.from_regex(r"[a-z]{2}(-[a-z]+)+-[0-9]", fullmatch=True)


# Feature: requirements-sync-agent, Property 17: Region parsing
# **Validates: Requirements 1.2, 1.6**
@settings(max_examples=100)
@given(_dns_label, _region, st.sampled_from(["", "mcp", "mcp/", "a/b?x=1"]))
def test_region_is_parsed_from_lambda_function_url(fn_id, region, path):
    assert parse_region(f"https://{fn_id}.lambda-url.{region}.on.aws/{path}") == region


# Feature: requirements-sync-agent, Property 17: Region parsing
# **Validates: Requirements 1.2, 1.6**
@settings(max_examples=100)
@given(st.lists(_dns_label, min_size=1, max_size=4))
def test_hostname_without_lambda_url_raises_sync_error(labels):
    host = ".".join(labels) + ".example.com"
    with pytest.raises(SyncError):
        parse_region(f"https://{host}/")


# --- Property 16: secrets never appear in output -----------------------------------------------

import contextlib  # noqa: E402
import io  # noqa: E402
import socket  # noqa: E402
import urllib.error  # noqa: E402
from unittest import mock  # noqa: E402

from sync_requirements import fetch_snapshot_payload  # noqa: E402

_secret = st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", min_size=20, max_size=40)
_SCENARIOS = ("success", "http_error", "url_error", "timeout", "jsonrpc_error", "bad_json")


class _FakeResponse:
    def __init__(self, raw: bytes):
        self._raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._raw


class _StubCredentials:
    def __init__(self, access_key, secret_key, token):
        self.access_key, self.secret_key, self.token = access_key, secret_key, token

    def get_frozen_credentials(self):
        return self


class _StubSession:
    def __init__(self, creds):
        self._creds = creds

    def get_credentials(self):
        return self._creds


# Feature: requirements-sync-agent, Property 16: Secrets never appear in output
# **Validates: Requirements 1.9**
@settings(max_examples=100, deadline=None)
@given(_secret, _secret, _secret, st.sampled_from(_SCENARIOS), st.integers(min_value=400, max_value=599))
def test_secrets_never_appear_in_output(access_key, secret_key, token, scenario, status):
    pytest.importorskip("botocore")
    import botocore.session

    seen_requests = []

    def fake_urlopen(request, timeout=None):
        seen_requests.append(request)
        if scenario == "http_error":
            raise urllib.error.HTTPError(request.full_url, status, "Server Error", {}, None)
        if scenario == "url_error":
            raise urllib.error.URLError(ConnectionRefusedError("refused"))
        if scenario == "timeout":
            raise socket.timeout("timed out")
        if scenario == "jsonrpc_error":
            return _FakeResponse(json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "boom"}}).encode())
        if scenario == "bad_json":
            return _FakeResponse(b"<html>not json")
        return _FakeResponse(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}).encode())

    creds = _StubCredentials(access_key, secret_key, token)
    out, err = io.StringIO(), io.StringIO()
    texts = []
    payload = None
    with mock.patch.object(botocore.session, "get_session", return_value=_StubSession(creds)), \
            mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            payload = fetch_snapshot_payload("https://abc123.lambda-url.us-east-1.on.aws/mcp", timeout=5)
        except SyncError as exc:
            texts.append(str(exc))
            texts.append(repr(exc))
    texts += [out.getvalue(), err.getvalue()]
    if payload is not None:
        texts.append(json.dumps(payload))

    assert (payload is not None) == (scenario == "success")
    assert len(seen_requests) == 1  # the request really was signed and sent to the mock only

    sent = {k.lower(): v for k, v in seen_requests[0].header_items()}
    forbidden = [secret_key, token]
    if sent.get("authorization"):
        forbidden.append(sent["authorization"])
    if sent.get("x-amz-security-token"):
        forbidden.append(sent["x-amz-security-token"])
    for text in texts:
        for value in forbidden:
            assert value not in text


# --- Task 7.4: unit tests for request building and error paths ----------------------------------
# Validates: Requirements 1.1, 1.3, 1.4, 1.5, 1.7, 1.8, 1.11
# No real network: urlopen is always mocked and botocore's session is a stub.

_URL = "https://abc123.lambda-url.us-east-1.on.aws/mcp"


def _fetch_with_mocks(monkeypatch, response, creds):
    """Run fetch_snapshot_payload with a stub session and a mocked urlopen.

    Returns (result, urlopen mock). `response` is bytes, or an exception to raise.
    """
    botocore_session = pytest.importorskip("botocore.session")
    monkeypatch.setattr(botocore_session, "get_session", lambda: _StubSession(creds))

    def fake_urlopen(request, timeout=None):
        if isinstance(response, BaseException):
            raise response
        return _FakeResponse(response)

    with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen) as urlopen_mock:
        result = fetch_snapshot_payload(_URL)
    return result, urlopen_mock


def test_request_payload_headers_and_timeout(monkeypatch):
    ok = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}).encode()
    creds = _StubCredentials("AKIAEXAMPLEEXAMPLE1", "s" * 40, "t" * 40)
    result, urlopen_mock = _fetch_with_mocks(monkeypatch, ok, creds)

    assert result == {"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}
    assert urlopen_mock.call_count == 1
    (request,), kwargs = urlopen_mock.call_args

    # Requirement 1.11: 35 s timeout; method and target (1.1).
    assert kwargs["timeout"] == 35
    assert request.get_method() == "POST"
    assert request.full_url == _URL

    # Requirement 1.1: JSON-RPC tools/call for current_requirements, no arguments.
    assert json.loads(request.data) == {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "current_requirements", "arguments": {}},
    }

    # Headers: JSON content type and accept, SigV4 headers present.
    headers = {k.lower(): v for k, v in request.header_items()}
    assert headers["content-type"] == "application/json"
    assert headers["accept"] == "application/json"
    assert headers["authorization"].startswith("AWS4-HMAC-SHA256 ")
    assert "/us-east-1/lambda/aws4_request" in headers["authorization"]
    assert "x-amz-date" in headers
    assert headers["x-amz-security-token"] == "t" * 40


def test_missing_mcp_url_is_a_sync_error(monkeypatch, capsys):
    monkeypatch.delenv("MCP_URL", raising=False)
    assert main([]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: ") and "MCP_URL" in err


def test_missing_credentials_is_a_sync_error(monkeypatch):
    with pytest.raises(SyncError, match="no AWS credentials"):
        _fetch_with_mocks(monkeypatch, b"{}", None)


def test_credential_loading_failure_is_a_sync_error(monkeypatch):
    botocore_session = pytest.importorskip("botocore.session")

    class _BrokenSession:
        def get_credentials(self):
            raise RuntimeError("profile not found: secret-profile-detail")

    monkeypatch.setattr(botocore_session, "get_session", lambda: _BrokenSession())
    with mock.patch("urllib.request.urlopen") as urlopen_mock:
        with pytest.raises(SyncError, match="could not load AWS credentials") as exc_info:
            fetch_snapshot_payload(_URL)
    assert "secret-profile-detail" not in str(exc_info.value)
    urlopen_mock.assert_not_called()


def test_jsonrpc_error_is_a_sync_error_with_server_message(monkeypatch):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "Method not found"}}).encode()
    creds = _StubCredentials("AKIAEXAMPLEEXAMPLE1", "s" * 40, None)
    with pytest.raises(SyncError, match="JSON-RPC error: Method not found"):
        _fetch_with_mocks(monkeypatch, body, creds)


def test_http_and_timeout_errors_are_sync_errors(monkeypatch):
    creds = _StubCredentials("AKIAEXAMPLEEXAMPLE1", "s" * 40, None)
    http_err = urllib.error.HTTPError(_URL, 403, "Forbidden", {}, None)
    with pytest.raises(SyncError, match="HTTP 403 Forbidden"):
        _fetch_with_mocks(monkeypatch, http_err, creds)
    with pytest.raises(SyncError, match="timed out after 35 s"):
        _fetch_with_mocks(monkeypatch, socket.timeout("timed out"), creds)


def _block_botocore(monkeypatch):
    """Make any `import botocore...` raise ImportError, even if it is installed or already loaded."""
    for name in [m for m in sys.modules if m == "botocore" or m.startswith("botocore.")]:
        monkeypatch.delitem(sys.modules, name)
    for name in ("botocore", "botocore.session", "botocore.auth", "botocore.awsrequest"):
        monkeypatch.setitem(sys.modules, name, None)  # None in sys.modules => ImportError on import


def test_missing_botocore_gives_clear_sync_error(monkeypatch):
    _block_botocore(monkeypatch)
    with mock.patch("urllib.request.urlopen") as urlopen_mock:
        with pytest.raises(SyncError, match="botocore is not installed"):
            fetch_snapshot_payload(_URL)
    urlopen_mock.assert_not_called()


def test_missing_botocore_reported_by_cli(monkeypatch, capsys):
    _block_botocore(monkeypatch)
    monkeypatch.setenv("MCP_URL", _URL)
    assert main([]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: botocore is not installed")


def test_from_file_path_never_imports_botocore(monkeypatch, tmp_path, capsys):
    _block_botocore(monkeypatch)
    monkeypatch.delenv("MCP_URL", raising=False)  # offline mode must not need the URL either
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir()
    # Parse path on its own, then the whole CLI; a botocore import would fail both.
    payload = extract_payload(json.loads(_FIXTURE_1114.read_text(encoding="utf-8")))
    assert parse_snapshot(payload).milestone_date == "2026-11-14"
    assert main(["--from-file", str(_FIXTURE_1114), "--specs-dir", str(specs_dir)]) == 0
    captured = capsys.readouterr()
    assert "Requirements sync report" in captured.out
    assert captured.err == ""
    assert sys.modules.get("botocore") is None  # still the blocked marker, nothing loaded it


# --- Task 8.2: CLI tests (Requirements 2.2, 6.2, 8.1, 8.2, 8.3, 8.5) ----------------------------

_BACKEND_REQS = _SOLUTION_ROOT / "backend" / "requirements.txt"
_SCRIPTS_REQS = _SOLUTION_ROOT / "scripts" / "requirements.txt"


def _tree_bytes(root: Path) -> dict:
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None) for p in sorted(root.rglob("*"))}


def test_dry_run_and_write_together_return_non_zero(tmp_path, capsys):
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir()
    try:
        code = main(["--from-file", str(_FIXTURE_1114), "--specs-dir", str(specs_dir), "--dry-run", "--write"])
    except SystemExit as exc:  # argparse rejects mutually exclusive options with exit status 2
        code = exc.code
    assert code not in (0, None)
    assert "not allowed with" in capsys.readouterr().err
    assert list(specs_dir.iterdir()) == []


def test_from_file_makes_no_network_call_with_sockets_blocked(monkeypatch, tmp_path, capsys):
    def _blocked(*args, **kwargs):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket, "socket", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(socket, "getaddrinfo", _blocked)
    monkeypatch.delenv("MCP_URL", raising=False)
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir()
    with mock.patch("urllib.request.urlopen", side_effect=_blocked) as urlopen_mock:
        assert main(["--from-file", str(_FIXTURE_1114), "--specs-dir", str(specs_dir)]) == 0
    urlopen_mock.assert_not_called()
    assert "Requirements sync report" in capsys.readouterr().out


def test_dry_run_leaves_temp_specs_directory_unchanged(tmp_path, capsys):
    specs_dir = tmp_path / "specs"
    (specs_dir / "map-visibility").mkdir(parents=True)
    (specs_dir / "map-visibility" / "requirements.md").write_text("Milestone **2026-11-07**\n", encoding="utf-8")
    (specs_dir / "other").mkdir()
    before = _tree_bytes(specs_dir)
    # Default mode and explicit --dry-run both write nothing, even though NEW categories exist.
    assert main(["--from-file", str(_FIXTURE_1114), "--specs-dir", str(specs_dir)]) == 0
    assert main(["--from-file", str(_FIXTURE_1114), "--specs-dir", str(specs_dir), "--dry-run"]) == 0
    assert _tree_bytes(specs_dir) == before
    assert "created:" not in capsys.readouterr().out


def test_exit_code_is_zero_when_differences_are_present(tmp_path, capsys):
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir()  # empty: every category is NEW, so the report has differences
    assert main(["--from-file", str(_FIXTURE_1114), "--specs-dir", str(specs_dir)]) == 0
    out = capsys.readouterr().out
    assert "NEW" in out
    assert "Existing specs match the server." not in out


def test_backend_requirements_exclude_botocore_and_scripts_requirements_include_it():
    backend = _BACKEND_REQS.read_text(encoding="utf-8").lower()
    scripts = _SCRIPTS_REQS.read_text(encoding="utf-8").lower()
    assert "botocore" not in backend
    assert "botocore" in scripts
