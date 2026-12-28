"""Hypothesis generators for the data-ingestion tests (design.md, Correctness Properties).

They do not import backend.services.sources. A schedule row is a plain dict
with the ScheduleRow fields: id, label, release_week, release_date, licence,
citation. Tests convert rows with `ScheduleRow(**row)`.
"""
from datetime import date

from hypothesis import strategies as st

from backend.core.schema import Dataset

DATASET_IDS = tuple(Dataset.REGION_TYPE)

# Plain text without control characters or surrogates; nothing path-like is generated.
_text = st.text(
    alphabet=st.characters(blacklist_categories=("Cs", "Cc")), min_size=1, max_size=40
)
_optional_text = st.one_of(st.none(), _text)

today_dates = st.dates(min_value=date(2026, 1, 1), max_value=date(2027, 12, 31))


@st.composite
def schedule_rows(draw, ds_id):
    """One schedule row: week and date are both set or both null."""
    if draw(st.booleans()):
        week = draw(st.integers(min_value=1, max_value=6))
        release_date = draw(today_dates)
    else:
        week, release_date = None, None
    return {
        "id": ds_id,
        "label": draw(_text),
        "release_week": week,
        "release_date": release_date,
        "licence": draw(_optional_text),
        "citation": draw(_optional_text),
    }


@st.composite
def schedules(draw):
    """1 to 8 rows with unique ids from Dataset.REGION_TYPE (7 ids exist, so up to 7)."""
    ids = draw(
        st.lists(
            st.sampled_from(DATASET_IDS),
            min_size=1,
            max_size=min(8, len(DATASET_IDS)),
            unique=True,
        )
    )
    return [draw(schedule_rows(i)) for i in ids]


# Arbitrary JSON values (what a corrupt or hand-edited manifest could hold).
_json_scalars = st.one_of(
    st.none(), st.booleans(), st.integers(), st.floats(allow_nan=False), st.text(max_size=20)
)
arbitrary_json = st.recursive(
    _json_scalars,
    lambda children: st.one_of(
        st.lists(children, max_size=3),
        st.dictionaries(st.text(max_size=10), children, max_size=3),
    ),
    max_leaves=8,
)

well_formed_entries = st.fixed_dictionaries(
    {
        "status": st.sampled_from(["loaded", "no data", "error"]),
        "rows": st.integers(min_value=0, max_value=100000),
    },
    optional={"week": st.integers(min_value=1, max_value=6)},
)

manifest_entries = st.one_of(well_formed_entries, arbitrary_json)


@st.composite
def manifests(draw, schedule=None):
    """A manifest dict. For each id: absent, well-formed or arbitrary JSON.

    Ids outside the schedule and extra top-level keys are included on purpose.
    """
    ids = list(DATASET_IDS) + ["UNSCHEDULED", "other"]
    datasets = {}
    for ds_id in ids:
        if draw(st.booleans()):  # present
            datasets[ds_id] = draw(manifest_entries)
    manifest = draw(
        st.dictionaries(
            st.sampled_from(["git_commit", "inputs", "graded", "weeks", "simplify_tolerance_deg", "x"]),
            arbitrary_json,
            max_size=4,
        )
    )
    manifest["datasets"] = datasets
    built_at = draw(st.one_of(st.none(), st.text(max_size=30), st.integers()))
    manifest["built_at"] = built_at
    return manifest


@st.composite
def catalogue_inputs(draw):
    """(manifest, schedule rows as dicts, today)."""
    return draw(manifests()), draw(schedules()), draw(today_dates)
