"""End-to-end tests over the synthetic corpus.

These are regression tests for *detection*, not just for code paths. The
generator plants a specific crime narrative; if a refactor stops the engine
rediscovering it, that is a real product regression and these fail.

Note what is deliberately NOT asserted: exact scores. Scores are a ranking
device and are expected to move as rules are tuned. What must not move is
whether the right entities surface and whether the headlines stay truthful.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from sutra.case import Case, load_case
from sutra.ingest.vault import EvidenceIntegrityError, EvidenceVault
from sutra.rules.base import all_rules
from sutra.schema import Confidence

# --- corpus fixtures -------------------------------------------------------


@pytest.fixture(scope="session")
def built(tmp_path_factory):
    """Generate, export, ingest and analyse once for the whole session."""
    from sutra.synth.exporters import export_corpus
    from sutra.synth.narrative import NarrativeBuilder

    root = tmp_path_factory.mktemp("sutra")
    builder = NarrativeBuilder()
    corpus = builder.build()
    export_corpus(corpus, root / "evidence", builder)
    case = load_case("TEST-001", root / "evidence", root / "vault")
    return builder, case


@pytest.fixture(scope="session")
def case(built) -> Case:
    return built[1]


@pytest.fixture(scope="session")
def builder(built):
    return built[0]


# --- evidence integrity ----------------------------------------------------


def test_every_file_is_hashed_and_verifies(case: Case):
    manifest = case.evidence_manifest()
    assert manifest, "no evidence registered"
    for row in manifest:
        assert len(row["sha256"]) == 64
        assert row["verified"] is True, f"{row['filename']} failed re-verification"


def test_vault_refuses_to_mutate_sealed_fields(tmp_path):
    vault = EvidenceVault(tmp_path / "v")
    f = tmp_path / "a.csv"
    f.write_text("x")
    sf = vault.register(f)
    with pytest.raises(EvidenceIntegrityError):
        vault.update(sf.source_id, sha256="0" * 64)


def test_registering_same_bytes_twice_is_idempotent(tmp_path):
    vault = EvidenceVault(tmp_path / "v")
    f = tmp_path / "a.csv"
    f.write_text("same content")
    first = vault.register(f)
    second = vault.register(f)
    assert first.source_id == second.source_id
    assert len(vault.all()) == 1


def test_every_record_traces_to_a_registered_source(case: Case):
    known = {sf.source_id for sf in case.vault.all()}
    for bucket in (case.ctx.calls, case.ctx.sessions,
                   case.ctx.transactions, case.ctx.social):
        for record in bucket:
            assert record.source_id in known


# --- parsing ---------------------------------------------------------------


def test_all_evidence_files_were_claimed_by_a_parser(case: Case):
    assert case.unparsed == [], f"unparsed: {[s.filename for s in case.unparsed]}"


def test_both_operator_formats_normalise_to_one_number_form(case: Case):
    """Operator A emits 09900…, operator B emits +919900…; both must converge."""
    numbers = set(case.ctx.calls_by_number)
    assert numbers, "no calls parsed"
    assert all(n.startswith("+91") for n in numbers), \
        "MSISDNs not normalised to E.164 — link analysis would fragment"


def test_timestamps_are_timezone_aware_utc(case: Case):
    for t in case.ctx.transactions[:200]:
        assert t.posted_at.tzinfo is not None
        assert t.posted_at.utcoffset() == timedelta(0)


def test_transactions_carry_a_time_not_just_a_date(case: Case):
    """Minute-level correlation is the core claim; midnight-only breaks it."""
    non_midnight = [t for t in case.ctx.transactions
                    if (t.posted_at.hour, t.posted_at.minute) != (0, 0)]
    assert len(non_midnight) > len(case.ctx.transactions) * 0.8


# --- the planted narrative must be rediscovered ----------------------------


EXPECTED_RULES = {
    "FIN-01", "FIN-02", "FIN-03", "FIN-04", "FIN-05", "FIN-08", "FIN-09",
    "FIN-10", "SOC-01", "SOC-02", "SOC-04", "TEL-01", "TEL-02", "TEL-05",
}


def test_every_planted_pattern_is_detected(case: Case):
    fired = set(case.assessment.by_rule())
    missing = EXPECTED_RULES - fired
    assert not missing, f"planted patterns not rediscovered: {sorted(missing)}"


def test_layer_one_mules_are_flagged(case: Case, builder):
    """All four beneficiary accounts must trip dormancy AND pass-through.

    Asserted against findings rather than the entity key: entities are keyed by
    resolved identity now, so a mule appears as "account:9887..." or under the
    identity that also holds their registered mobile.
    """
    by_entity: dict[str, set[str]] = {}
    for f in case.assessment.findings:
        by_entity.setdefault(f.entity, set()).add(f.rule_id)
    for account in builder.layer1:
        fired = by_entity.get(account.number, set())
        assert fired, f"{account.number} produced no findings"
        assert {"FIN-01", "FIN-02"} <= fired, \
            f"{account.number} fired only {sorted(fired)}"


def test_entity_resolution_makes_scores_cross_domain(case: Case, builder):
    """The point of resolution: a mule's account and phone score as one actor.

    Before rollup every alert was financial-only, because FIN rules attach to an
    account and TEL rules to a number. If this regresses, the cross-domain
    multiplier silently stops engaging and syndicates look like unrelated
    financial alerts again.
    """
    multi = [e for e in case.assessment.ranked(limit=50) if len(e.domains) > 1]
    assert multi, "no entity spans more than one domain after resolution"


def test_identity_confidence_is_the_weakest_link(case: Case):
    """An identity built through any inferred link is a lead, not evidence."""
    from sutra.schema import Confidence

    for identity in case.identities:
        weakest = min((ln.confidence for ln in identity.links),
                      key=[Confidence.INFERRED, Confidence.CORROBORATED,
                           Confidence.CONFIRMED].index)
        assert identity.confidence is weakest
        assert identity.court_safe == (weakest is not Confidence.INFERRED)


def test_kyc_bridges_account_to_telecom(case: Case, builder):
    """Without the KYC master, entity resolution across domains is impossible."""
    assert case.ctx.profiles, "no KYC profiles ingested"
    bridged = [i for i in case.identities
               if i.identifiers.get("account") and i.identifiers.get("msisdn")]
    assert bridged, "no identity joins an account to a mobile number"


def test_burner_handset_is_identified_by_imei(case: Case, builder):
    churn = case.assessment.by_rule()["TEL-02"]
    assert builder.burner.imei in {f.entity for f in churn}


def test_cross_state_reuse_is_a_confirmed_link(case: Case, builder):
    """FIN-08 rests on an exact identifier match, so it must not be INFERRED."""
    findings = case.assessment.by_rule()["FIN-08"]
    flagged = {f.entity for f in findings}
    assert flagged & {a.number for a in builder.prior_case_accounts}
    assert all(f.confidence is Confidence.CONFIRMED for f in findings)


def test_ott_session_detected_without_a_voice_call(case: Case):
    findings = case.assessment.by_rule()["TEL-05"]
    assert any(f.context["minutes"] >= 40 for f in findings), \
        "the 47-minute digital-arrest session was not found"


def test_broadcast_coupling_requires_repetition(case: Case):
    """SOC-01 must rest on repeated occasions, never a single coincidence."""
    for f in case.assessment.by_rule()["SOC-01"]:
        assert f.context["occasions"] >= 3


# --- discrimination: the rules must not fire on ordinary behaviour ---------


def test_legitimate_accounts_are_not_flagged(case: Case, builder):
    """Salaried accounts are in the same evidence file as the mules."""
    legit = {a.number for a in builder.c.accounts if a.layer == -1}
    present = legit & set(case.ctx.txns_by_account)
    assert len(present) > 20, "test is vacuous — no legitimate accounts ingested"
    flagged = present & set(case.assessment.entities)
    assert not flagged, f"false positives on ordinary accounts: {sorted(flagged)[:5]}"


def test_background_subscribers_are_not_flagged_as_burners(case: Case, builder):
    background = {p.msisdn for p in builder.c.persons if p.role == "background"}
    burners = {f.entity for f in case.assessment.by_rule()["TEL-01"]}
    assert not (burners & background), "burner rule fired on ordinary subscribers"


# --- policy invariants -----------------------------------------------------


def test_no_finding_exists_without_evidence(case: Case):
    for f in case.assessment.findings:
        assert f.evidence, f"{f.rule_id} produced an unexplained finding"


def test_score_is_never_available_without_reasons(case: Case):
    for entry in case.assessment.ranked(alertable_only=False):
        assert entry.reasons(), f"{entry.entity} has a score but no explanation"


def test_non_standalone_rules_cannot_alert_alone(case: Case):
    """TEL-06 and SOC-05 are leads, not alerts — see AGENTS.md."""
    non_standalone = {r.rule_id for r in all_rules() if not r.standalone}
    for entry in case.assessment.entities.values():
        if set(entry.rule_ids) <= non_standalone:
            assert not entry.alertable, \
                f"{entry.entity} alerts on non-standalone rules only"


def test_every_rule_documents_all_five_parts(case: Case):
    for rule in all_rules():
        card = rule.describe()
        for part in ("trigger", "why", "innocent_explanation", "corroboration", "action"):
            assert card[part].strip(), f"{rule.rule_id} is missing '{part}'"


def test_percentages_in_headlines_are_plausible(case: Case):
    """A headline claiming >100% dissipation reads as an arithmetic error."""
    import re

    for f in case.assessment.findings:
        for pct in re.findall(r"(\d+)% of the funds", f.headline):
            assert int(pct) <= 100, f"{f.rule_id}: {f.headline}"
