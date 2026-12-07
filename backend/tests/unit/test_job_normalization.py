"""Regression tests for job normalization found in the Phase 4 data audit.

Records below are shaped like real Arbeitnow postings stored in Neon (titles,
locations, tags and short description excerpts only).
"""

from __future__ import annotations

import pytest

from app.clients.job_api_client import RawJobPosting
from app.services.job_ingestor import clean_html_text, infer_is_remote, normalize_raw_job
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)


def posting(
    *,
    title: str,
    description: str = "",
    location: str | None = None,
    remote: bool | None = False,
    tags: list[str] | None = None,
    company: str = "Acme",
) -> RawJobPosting:
    return RawJobPosting(
        title=title,
        company=company,
        description=description,
        url="https://www.arbeitnow.com/jobs/x",
        source="arbeitnow",
        published_at=None,
        salary_min=None,
        salary_max=None,
        external_id="x",
        location=location,
        remote=remote,
        tags=tags or [],
        job_types=[],
    )


# --- HTML cleaning -----------------------------------------------------------

TIDE_EXCERPT = (
    "in accordance with &lt;/em&gt;&lt;em data-stringify-type=&quot;italic&quot;&gt;"
    "&lt;a class=&quot;c-link&quot; href=&quot;https://assets.example.net/x&quot;&gt;"
    "Privacy Notice&lt;/a&gt;&lt;/em&gt;"
)


def test_entity_escaped_html_is_unescaped_before_parsing() -> None:
    text = clean_html_text(TIDE_EXCERPT)
    assert text == "in accordance with Privacy Notice"
    assert "<" not in text and "c-link" not in text and "href" not in text


def test_double_escaped_html_is_cleaned() -> None:
    raw = "&amp;lt;p&amp;gt;Python and FastAPI&amp;lt;/p&amp;gt;"
    assert clean_html_text(raw) == "Python and FastAPI"


def test_mixed_real_and_escaped_html() -> None:
    raw = "<p>Python</p>&lt;ul&gt;&lt;li&gt;FastAPI&lt;/li&gt;&lt;/ul&gt;"
    assert clean_html_text(raw) == "Python\n\nFastAPI"


def test_plain_html_and_entities_in_text_are_unchanged() -> None:
    raw = "<p>AT&amp;T &amp; R&amp;D teams</p><ul><li>Docker&nbsp;skills</li></ul>"
    assert clean_html_text(raw) == "AT&T & R&D teams\n\nDocker\xa0skills"
    assert clean_html_text("No markup at all.") == "No markup at all."
    assert clean_html_text("   ") == ""


def test_escaped_text_that_is_not_markup_is_kept() -> None:
    # "&lt; 5 years" is not a tag: it stays as literal text.
    assert clean_html_text("<p>&lt; 5 years experience</p>") == "< 5 years experience"


# --- remote inference --------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "location", "provider", "tags", "expected"),
    [
        # Provider flag missing, listing says remote (from the audit).
        (
            "AI Benchmark Engineer | Native Language Specialist - Dutch - Remote",
            "Netherlands (Remote)",
            False,
            [],
            True,
        ),
        (
            "2027 Hiring Opportunities – Senior/Principal Statistician Consultant (Remote in UK)",
            None,
            False,
            [],
            True,
        ),
        ("Security Lead (Remote - France)", "France", False, ["R&D"], True),
        ("Content Writer", "Remote (Europe)", False, [], True),
        ("Senior Sales Executive (m|w|d) 100 % Remote DE", "Hamburg", False, [], True),
        ("Care Expert - France", "Anywhere in France", False, [], True),
        ("Senior E-Commerce Manager", "Homeoffice", False, [], True),
        ("Backend Engineer", "Berlin", False, ["Remote"], True),
        ("Backend Engineer", "Berlin", True, [], True),
        # Hybrid wording wins, even over the provider flag.
        (
            "Junior/ Professional Controller (E-Commerce) (m/w/d) | Flexible Remote-Option",
            "Hamburg",
            False,
            [],
            False,
        ),
        ("Data Analyst (Hybrid)", "Munich", True, [], False),
        ("Engineer – 2 days remote per week", "Berlin", True, [], False),
        ("Entwickler (m/w/d) – Remote möglich", "Köln", True, [], False),
        ("Projektleiter, mobiles Arbeiten", "Hamburg", True, [], False),
        # No signal at all.
        ("Account Executive", "Paris", False, [], False),
        ("Account Executive", None, None, [], False),
        ("Remotely interesting role", "Berlin", False, [], False),
    ],
)
def test_infer_is_remote(
    title: str, location: str | None, provider: bool | None, tags: list[str], expected: bool
) -> None:
    assert (
        infer_is_remote(provider_remote=provider, title=title, location=location, tags=tags)
        is expected
    )


def test_description_is_not_used_for_remote() -> None:
    record = normalize_raw_job(
        posting(
            title="Office Manager",
            location="Berlin",
            description="<p>Benefits: remote work budget, 2 remote days.</p>",
        ),
        SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH),
    )
    assert record.is_remote is False


# --- normalization of audit records ------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        posting(
            title="Account Executive",
            company="Vega",
            description="<p>Build the commercial playbook as you go: sales process, deals.</p>",
        ),
        posting(
            title="Account Executive 🇫🇷 (Public Sector)",
            company="Alan",
            description=(
                "<p>Launch and run our go-to-market for the FPT.</p>"
                "<p>Can lead C-level discussions and influence key decision makers.</p>"
            ),
        ),
        posting(title="Account Executive", company="tide", description=TIDE_EXCERPT),
        posting(
            title="AI native | Senior Product Designer",
            company="Simvia",
            description="<p>At Simvia, agents are part of every R&amp;D member's daily work.</p>",
        ),
        posting(title="Security Lead (Remote - France)", company="EverAI", tags=["R&D"]),
        posting(
            title="Senior Berater (m/w/d)",
            description="<p>Als erfahrene:r Projektplaner:in und überzeugende:r Berater:in</p>",
        ),
        posting(
            title="Program Manager",
            description="<p>Own the Go-Live and go beyond the plan, go into detail.</p>",
        ),
    ],
    ids=[
        "vega-as-you-go",
        "alan-gtm-c-level",
        "tide-c-link",
        "simvia-rnd",
        "everai-tag",
        "german-r",
        "go-live",
    ],
)
def test_audit_false_positives_produce_no_language_skills(
    raw: RawJobPosting, taxonomy: SkillTaxonomy
) -> None:
    record = normalize_raw_job(raw, taxonomy)
    skills = set(record.required_skills) | set(record.preferred_skills)
    assert not skills & {"Go", "C", "R"}, skills


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            posting(
                title="Embedded Firmware Engineer",
                description="<p>Reading or writing C/C++ for firmware and embedded systems.</p>",
            ),
            {"C", "C++"},
        ),
        (posting(title="Embedded C Developer", description="<p>Embedded C on STM32.</p>"), {"C"}),
        (
            posting(
                title="Data Scientist",
                description="<ul><li>Strong skills in Python, R and SQL</li></ul>",
            ),
            {"Python", "R", "SQL"},
        ),
        (
            posting(title="Biostatistician", description="<p>Programming in SAS or R.</p>"),
            {"R"},
        ),
        (posting(title="Go Developer", description="<p>Write Go services.</p>"), {"Go"}),
        (posting(title="Backend Engineer", description="<p>Golang microservices</p>"), {"Go"}),
        (posting(title="Backend Engineer", tags=["Go", "R"]), {"Go", "R"}),
        (
            posting(title="Systems Engineer", description="<p>C, C++ or Rust; ANSI C.</p>"),
            {"C", "C++", "Rust"},
        ),
    ],
    ids=[
        "c-cpp",
        "embedded-c",
        "python-r-sql",
        "sas-or-r",
        "go-dev",
        "golang",
        "exact-tags",
        "c-list",
    ],
)
def test_real_technical_mentions_still_match(
    raw: RawJobPosting, expected: set[str], taxonomy: SkillTaxonomy
) -> None:
    record = normalize_raw_job(raw, taxonomy)
    skills = set(record.required_skills) | set(record.preferred_skills)
    assert expected <= skills, skills


def test_escaped_html_no_longer_reaches_description_or_hash(taxonomy: SkillTaxonomy) -> None:
    escaped = normalize_raw_job(
        posting(title="Account Executive", description=TIDE_EXCERPT), taxonomy
    )
    plain = normalize_raw_job(
        posting(
            title="Account Executive",
            description='in accordance with <em><a href="https://x">Privacy Notice</a></em>',
        ),
        taxonomy,
    )
    assert escaped.description_clean == "in accordance with Privacy Notice"
    # Same visible text -> same content hash, so escaped and plain copies dedupe.
    assert escaped.content_hash == plain.content_hash


# --- Go false positives left after the first dry run --------------------------


@pytest.mark.parametrize(
    "raw",
    [
        posting(
            title="Applied AI Engineer, Digital Natives",
            tags=["Go To Market"],
            description="<p>Partner with customers to ship LLM products.</p>",
        ),
        posting(
            title="IT Warehouse Onsite Engineer, IT",
            tags=["Engineering"],
            description=(
                "<p>Vinted Go enhances the shipping experience.</p>"
                "<ul><li>Maintain IT Hardware equipment across Vinted Go locations.</li></ul>"
            ),
        ),
        posting(
            title="Karriereschritt für (Bilanz)Buchhalter | Senior Accountant (m/w/d)",
            tags=["Accounting", "high school or equivalent"],
            description="<ul><li>Projektsteuerung: Begleitung von Go Lives, Rollouts</li></ul>",
        ),
        posting(
            title="Senior Accountant (m/w/d) D365 Digitalisation",
            tags=["Accounting"],
            description="<p>Begleitung von Go Lives, Rollouts &amp; Weiterentwicklung</p>",
        ),
    ],
    ids=["tag-go-to-market", "vinted-go", "go-lives-1", "go-lives-2"],
)
def test_go_false_positives_from_dry_run(raw: RawJobPosting, taxonomy: SkillTaxonomy) -> None:
    record = normalize_raw_job(raw, taxonomy)
    assert "Go" not in set(record.required_skills) | set(record.preferred_skills)


@pytest.mark.parametrize(
    "raw",
    [
        posting(title="Go Developer"),
        posting(title="Go Engineer"),
        posting(title="Senior Go Engineer", tags=["Go To Market"]),
        posting(title="Senior DevOps Engineer", description="<p>Python, Go, or Bash</p>"),
        posting(title="Senior Mobile Engineer", description="<p>Backend: Go, Node.js</p>"),
        posting(title="Software Engineer", description="<p>Backend Engineer (Golang)</p>"),
        posting(title="Backend Engineer", tags=["Go"]),
        posting(title="Backend Engineer", tags=["Golang"]),
    ],
    ids=[
        "go-developer",
        "go-engineer",
        "go-engineer-with-gtm-tag",
        "python-go-bash",
        "backend-go-node",
        "golang",
        "structured-tag-go",
        "structured-tag-golang",
    ],
)
def test_go_real_matches_survive(raw: RawJobPosting, taxonomy: SkillTaxonomy) -> None:
    record = normalize_raw_job(raw, taxonomy)
    assert "Go" in set(record.required_skills) | set(record.preferred_skills)
