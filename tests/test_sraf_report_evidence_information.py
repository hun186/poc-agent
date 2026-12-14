"""Short Evidence signal tests use no ES, SQL, model or external services."""
from agent.utils.report_evidence_information import (
    SCHEMA, assess_report_evidence_information as assess,
    evidence_information_notice,
)


def test_single_short_sentence_warns_without_dropping_its_reference():
    rows = [{"ref_no": 1, "note": "習近平會見某代表。"}]
    snapshot = [dict(row) for row in rows]
    quality = assess(rows)
    assert quality["schema"] == SCHEMA
    assert quality["rows"] == 1
    assert quality["status"] == "limited_text"
    assert quality["short_notes"] == 1
    assert "文字過短" in evidence_information_notice(quality)
    assert rows == snapshot


def test_date_only_evidence_warns_not_invents_event_content():
    quality = assess([{"ref_no": 1, "note": "2023-08-24"}])
    assert quality["date_only_notes"] == 1
    assert quality["status"] == "limited_text"
    assert "因果關係" in evidence_information_notice(quality)


def test_multiple_detailed_evidence_has_no_automatic_sufficiency_claim():
    rows = [{"ref_no": n, "note": "活動描述與背景資料。" * 15}
            for n in range(1, 5)]
    quality = assess(rows)
    assert quality["status"] == "measured_only"
    assert quality["rows"] == 4
    assert quality["short_notes"] == 0
    assert quality["date_only_notes"] == 0
    assert evidence_information_notice(quality) is None
    assert "fact_checked" not in quality


def test_no_evidence_is_handled_by_separate_guard():
    assert assess([])["status"] == "no_evidence"
    assert evidence_information_notice(assess([])) is None


def test_invalid_rows_fail_closed_without_leaking_private_notes():
    for rows in (
        None, {}, [None], [{"ref_no": True, "note": "x"}],
        [{"ref_no": 1, "note": 123}], [{"ref_no": 1, "note": "x" * 50001}],
        [{"ref_no": 1, "note": "x"}, {"ref_no": 1, "note": "y"}],
        [{"ref_no": i, "note": "x"} for i in range(501)],
    ):
        quality = assess(rows)
        assert quality["status"] == "not_assessed"
        assert quality["rows"] == 0
        assert "x" not in str(quality)
        assert evidence_information_notice(quality)


def test_final_evidence_limits_counts_union_not_sum_and_qualifies_only_all():
    from agent.utils.report_evidence_information import (
        assess_report_evidence_limits, evidence_limits_notice,
    )
    rows = [{"ref_no": 1, "scope": "meta", "note": "private note"},
            {"ref_no": 2, "scope": "meta"},
            {"ref_no": 3, "scope": "mixed"}]
    window = {"contained": [2], "overlap_only": [1, 3], "outside": [],
              "mixed": [], "unknown": []}
    info = assess_report_evidence_limits(rows, window)
    assert info["metadata_only"] == info["temporal_limited"] == 2
    assert info["either_limited"] == info["rows"] == 3
    assert info["status"] == "all_rows_limited"
    assert "private note" not in str(info)
    assert "不代表片段必然無關" in evidence_limits_notice(info)
    window["overlap_only"] = [1]
    window["unknown"] = [3]
    info = assess_report_evidence_limits(rows, window)
    assert info["status"] == "measured_only"
    assert evidence_limits_notice(info) is None
    assert assess_report_evidence_limits(rows[:2])["status"] == "all_rows_limited"
    assert assess_report_evidence_limits([])["status"] == "no_evidence"
    assert assess_report_evidence_limits([{"ref_no": 1, "weak": True}])["status"] == "measured_only"


def test_final_evidence_limits_abstains_on_malformed_partition():
    from agent.utils.report_evidence_information import (
        assess_report_evidence_limits, evidence_limits_notice,
    )
    rows = [{"ref_no": 1, "scope": "meta"}, {"ref_no": 2}]
    valid = {"contained": [2], "overlap_only": [1], "outside": [],
             "mixed": [], "unknown": []}
    for invalid in ({}, {**valid, "unknown": [1]}, {**valid, "contained": []},
                    {**valid, "contained": [True]}, {**valid, "outside": [9]},
                    {**valid, "mixed": "PRIVATE"}):
        info = assess_report_evidence_limits(rows, invalid)
        assert info["status"] == "not_assessed"
        assert evidence_limits_notice(info) is None
        assert "PRIVATE" not in str(info)
    assert assess_report_evidence_limits(rows + rows)["status"] == "not_assessed"
