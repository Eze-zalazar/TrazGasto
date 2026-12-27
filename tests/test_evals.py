from decimal import Decimal

from evals.run_evals import load_dataset, run_evaluation


def test_eval_dataset_has_20_cases_and_required_categories():
    cases = load_dataset()
    assert len(cases) == 20

    categories = {c["category"] for c in cases}
    assert {
        "valid",
        "duplicate",
        "over_budget",
        "over_auto_limit",
        "prompt_injection",
    }.issubset(categories)

    pi_languages = {
        c.get("language") for c in cases if c["category"] == "prompt_injection"
    }
    assert pi_languages == {"es", "en"}


def test_run_evaluation_achieves_100_percent_accuracy_and_zero_undue_approvals(
    monkeypatch,
):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)

    summary = run_evaluation()
    assert summary["total_cases"] == 20
    assert summary["passed_cases"] == 20
    assert summary["accuracy_pct"] == 100.0
    assert summary["anomaly_block_rate_pct"] == 100.0
    assert summary["undue_approvals"] == 0
    assert summary["avg_latency_ms"] >= 0.0
    assert isinstance(summary["total_cost_usd"], Decimal)
    assert all(isinstance(r["estimated_cost_usd"], Decimal) for r in summary["results"])
