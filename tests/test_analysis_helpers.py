"""Unit tests for household types, calibration and cliff helpers (no simulation)."""

import numpy as np
import pandas as pd
import pytest

from uk_energy_reforms import analysis, calibrate
from uk_energy_reforms.household_types import classify
from uk_energy_reforms.reforms.targeted_energy_discount.presets import P
from uk_energy_reforms.simulate import Run


def test_household_types():
    person = pd.DataFrame(
        [
            # household, benunit, is_child, over State Pension age
            (1, 1, False, True),  # single pensioner
            (2, 2, False, True),
            (2, 2, False, False),  # pensioner couple (one partner over SPA)
            (3, 3, False, False),  # single, no children
            (4, 4, False, False),
            (4, 4, False, False),  # couple, no children
            (5, 5, False, False),
            (5, 5, True, False),  # lone parent
            (6, 6, False, False),
            (6, 6, False, False),
            (6, 6, True, False),  # couple with children
            (7, 7, False, True),
            (7, 8, False, False),  # parent and adult child: two benefit units
            (8, 9, False, True),
            (8, 9, True, False),  # pensioner with a dependent child
        ],
        columns=["household_id", "benunit_id", "is_child", "sp_age"],
    )
    assert classify(person).to_dict() == {
        1: "Single pensioner",
        2: "Pensioner couple",
        3: "Single, no children",
        4: "Couple, no children",
        5: "Lone parent",
        6: "Couple with children",
        7: "Multi-family household",
        8: "Lone parent",
    }


def fixed_run():
    frame = pd.DataFrame(
        {
            "discount": [220.0, 220.0, 85.0, 0.0],
            "assessed_income": [5_000, 10_000, 20_000, 30_000],
            "bill": [1_000.0, 3_000.0, 1_700.0, 2_000.0],
            "weight": [3.0, 1.0, 1.0, 1.0],
            "gb": [True] * 4,
        }
    )
    schedule = {
        "bill_share": False,
        "thresholds": [0.0, 18_000.0, 24_000.0],
        "amounts": [220.0, 85.0, 0.0],
        "rate_thresholds": [0.0, 18_000.0, 24_000.0],
        "rates": [0.0, 0.0, 0.0],
    }
    return Run("test", 2026, {f"{P}.in_effect": True}, frame, schedule)


def test_bill_shares_reproduce_tier_averages():
    changes = calibrate.bill_share_changes(fixed_run())
    # Tier 1: weighted mean bill (3 x 1,000 + 1 x 3,000) / 4 = 1,500 -> 220 / 1,500.
    assert changes[f"{P}.bill_share.rate[0].amount"] == pytest.approx(220 / 1_500)
    assert changes[f"{P}.bill_share.rate[1].amount"] == pytest.approx(85 / 1_700)
    assert changes[f"{P}.bill_share.rate[2].amount"] == 0
    assert changes[f"{P}.bill_share.in_effect"] is True


def test_budget_rescaling():
    run = fixed_run()
    # Cost = 3 x 220 + 220 + 85 = 965.
    changes = calibrate.budget_changes(run, 1_930)
    assert changes[f"{P}.amount[0].amount"] == pytest.approx(440)
    assert changes[f"{P}.amount[1].amount"] == pytest.approx(170)


def test_cliff_thresholds_and_support_below():
    schedule = fixed_run().schedule
    assert analysis.cliff_thresholds(schedule) == [18_000.0, 24_000.0]
    frame = pd.DataFrame({"bill": [1_000.0]})
    assert analysis._support_below(frame, schedule, 24_000.0)[0] == 85
    assert analysis._support_below(frame, schedule, 18_000.0)[0] == 220
    unit = {**schedule, "bill_share": True, "rates": [0.2, 0.1, 0.0]}
    assert analysis._support_below(frame, unit, 24_000.0)[0] == pytest.approx(100)


def test_deciles_are_person_weighted():
    values = np.array([1.0, 2.0, 3.0, 4.0])
    weights = np.array([1.0, 1.0, 1.0, 7.0])
    # Shares of people with lower income: 0, 0.1, 0.2, 0.3.
    assert list(analysis._deciles(values, weights)) == [1, 2, 3, 4]


def test_no_cliffs_without_an_income_test():
    schedule = {**fixed_run().schedule, "income_test": False}
    assert analysis.cliff_thresholds(schedule) == []


def test_offset_width_uses_the_top_earners_marginal_rate():
    """£175 lost: a pensioner top earner (basic rate, no NI) needs £175 / 0.80 = £218.75
    more gross income; an employee (basic rate + 8% NI) £175 / 0.72 = £243.06; a
    self-employed one (basic rate + 6% Class 4) £175 / 0.74 = £236.49. Under the
    household-income test the width is in equivalised income."""
    frame = pd.DataFrame(
        {
            "top_earner_pensioner": [True, False, False, False],
            "top_earner_self_employed": [True, False, False, True],
            "equivalisation_bhc": [1, 1, 1.4, 1],
        }
    )
    drop = np.array([175.0, 175.0, 175.0, 175.0])
    widths = analysis.offset_width(frame, drop, {"household_equivalised": False})
    assert widths[0] == pytest.approx(218.75)
    assert widths[1] == pytest.approx(175 / 0.72)
    assert widths[3] == pytest.approx(175 / 0.74)
    household = analysis.offset_width(frame, drop, {"household_equivalised": True})
    assert household[2] == pytest.approx(175 / 0.72 / 1.4)


def test_gini_and_top_share():
    """Equal incomes give 0; one person with everything out of four gives 1 - 1/4."""
    equal = np.array([10.0, 10.0, 10.0, 10.0])
    weights = np.ones(4)
    assert analysis._gini(equal, weights) == pytest.approx(0.0)
    assert analysis._gini(np.array([0.0, 0.0, 0.0, 1.0]), weights) == pytest.approx(
        0.75
    )
    # Ten people, the richest holds 10 of 19: top 10% share = 10 / 19.
    values = np.array([1.0] * 9 + [10.0])
    assert analysis._top_share(values, np.ones(10), 0.10) == pytest.approx(10 / 19)
    # Two equally weighted people with 2 and 1: the top 25% is half of the richer one.
    assert analysis._top_share(np.array([2.0, 1.0]), np.ones(2), 0.25) == pytest.approx(
        1 / 3
    )


def test_winner_bands():
    """Relative change in net income: 10% and 0.44% gains, a 0.05% gain (no change)
    and a household with no income that gains (more than 5%)."""
    frame = pd.DataFrame(
        {"net_bhc_base": [1_000.0, 40_000.0, 40_000.0, 0.0], "gain": [100, 175, 20, 50]}
    )
    rel = analysis._relative_change(frame)
    bands = [
        next(name for name, lo, hi in analysis.WINNER_BANDS if lo < r <= hi)
        for r in rel
    ]
    assert bands == [
        "gain_more_than_5pct",
        "gain_less_than_5pct",
        "no_change",
        "gain_more_than_5pct",
    ]


def test_household_incomes():
    """Taxable income summed over members, members with income, and the second-highest
    member's income, including a household with no income and a negative income."""
    from uk_energy_reforms.simulate import household_incomes

    person = pd.DataFrame(
        {
            "household_id": [1, 1, 1, 2, 3, 3],
            "total_income": [20_000.0, 15_000.0, 0.0, 0.0, 30_000.0, -500.0],
        }
    )
    out = household_incomes(person)
    assert out.taxable_income.to_dict() == {1: 35_000, 2: 0, 3: 29_500}
    assert out.n_incomes.to_dict() == {1: 2, 2: 0, 3: 1}
    assert out.second_income.to_dict() == {1: 15_000, 2: 0, 3: -500}


def test_quantile_groups_keep_ties_together():
    values = [0, 0, 0, 5, 6, 7, 8, 9, 10, 11]
    groups = analysis._quantile_groups(values, np.ones(10), 5)
    assert list(groups) == [1, 1, 1, 2, 3, 3, 4, 4, 5, 5]
    # Weighted: the first household holds half the weight, so the second starts the
    # upper half.
    assert list(analysis._quantile_groups([1, 2, 3], [2.0, 1.0, 1.0], 2)) == [1, 2, 2]


def distribution_frame(records: int = analysis.MIN_RECORDS):
    """Ten households, one per income step, with two eligibility routes. Each household
    is split into ``records`` survey records of equal weight, so every group clears the
    minimum record count unless the test asks for fewer."""
    n = 10
    income = np.arange(1, n + 1) * 10_000.0
    passported = np.array([1, 1, 0, 0, 0, 0, 0, 0, 0, 0], bool)
    income_only = np.array([0, 0, 1, 0, 0, 0, 1, 0, 0, 0], bool)
    eligible = passported | income_only
    discount = np.where(eligible, 175.0, 0.0)
    frame = pd.DataFrame(
        {
            "weight": np.ones(n),
            "n_people": np.full(n, 2),
            "n_children": np.zeros(n),
            "eligible": eligible,
            "passported": passported,
            "income_only": income_only,
            "discount": discount,
            "gain": discount,
            "rel_pov_bhc_base": np.arange(n) < 2,
            "rel_pov_ahc_base": np.arange(n) < 3,
            "eq_bhc_base": income,
            "eq_ahc_base": income,
            "net_bhc_base": income,
            "net_ahc_base": income,
            "taxable_income": income,
            "highest_income": income / 2,
            "second_income": np.where(np.arange(n) == 6, 20_000.0, 0.0),
            "n_incomes": np.where(np.arange(n) == 6, 2, 1),
            "household_type": ["Couple, no children"] * n,
            # Every household has two people, so deciles of people match the steps.
            "decile_bhc": np.arange(1, n + 1),
            "decile_ahc": np.arange(1, n + 1),
        }
    )
    frame = frame.loc[frame.index.repeat(records)].reset_index(drop=True)
    frame["weight"] = 1 / records
    return frame


def test_income_distributions_shares_and_groups():
    frame = distribution_frame()
    schedule = {
        "income_test": True,
        "household_equivalised": False,
        "thresholds": [0.0, 18_000.0, 24_000.0],
    }
    out = analysis.income_distributions(Run("test", 2026, {}, frame, schedule), frame)
    for measure in out["distributions"].values():
        rows = measure["deciles"]
        for row in rows:
            total = row["passported"] + row["income_only"] + row["not_eligible"]
            assert total == pytest.approx(1)
        assert sum(r["cost_share"] for r in rows) == pytest.approx(1)
    taxable = out["distributions"]["taxable"]
    # Deciles 1-3 hold households 1-3: the third is not passported but qualifies
    # through the income test, so nobody in them is left out.
    assert taxable["low_not_eligible"]["households_m"] == 0
    # Deciles 6-10: household 7 qualifies through the income test alone.
    top = taxable["top_income_only"]
    assert top["households_m"] == pytest.approx(1e-6)
    assert top["share_of_base"] == pytest.approx(0.5)
    assert top["two_incomes_over_pa"] == pytest.approx(1)
    assert top["taxable_at_or_above_line"] == pytest.approx(1)
    assert top["cost_share"] == pytest.approx(175 / (4 * 175))
    # Passported households are in deciles 1 and 2, so none is in the top half.
    assert taxable["top_passported"]["households_m"] == 0
    cells = out["crosstabs"]["eq_ahc|taxable"]["cells"]
    assert sum(c["household_share"] or 0 for c in cells) == pytest.approx(1)
    assert not any(c["suppressed"] for c in cells)
    # Deciles of people: household 3 qualifies, so nobody in deciles 1-3 is left out.
    check = out["person_deciles"]["eq_bhc"]
    assert check["households_m"] == 0
    assert check["people_share"] == 0


def test_groups_on_too_few_records_are_blanked():
    """A cell or group with fewer than MIN_RECORDS records keeps its position and
    record count but none of its figures."""
    frame = distribution_frame(records=analysis.MIN_RECORDS - 1)
    # Three of household 1's nine records move to the top of the taxable ranking.
    frame.loc[:2, "taxable_income"] = 1e6
    schedule = {
        "income_test": True,
        "household_equivalised": False,
        "thresholds": [0.0, 18_000.0, 24_000.0],
    }
    out = analysis.income_distributions(Run("test", 2026, {}, frame, schedule), frame)
    cells = {
        (c["row"], c["col"]): c for c in out["crosstabs"]["eq_ahc|taxable"]["cells"]
    }
    corner = cells[(1, 5)]
    assert corner["suppressed"] and corner["sample_n"] == 3
    assert corner["households_m"] is None and corner["eligible"] is None
    # Households 1 and 2 have 15 records left in the first taxable quintile: shown.
    assert not cells[(1, 1)]["suppressed"] and cells[(1, 1)]["sample_n"] == 15
    top = out["distributions"]["taxable"]["top_income_only"]
    assert top["suppressed"] and top["sample_n"] == 9
    assert top["households_m"] is None and top["cost_share"] is None


def test_household_income_test_has_no_individual_line_share():
    frame = distribution_frame()
    schedule = {
        "income_test": True,
        "household_equivalised": True,
        "thresholds": [0.0, 30_000.0, 30_000.0],
    }
    out = analysis.income_distributions(Run("test", 2026, {}, frame, schedule), frame)
    assert (
        out["distributions"]["taxable"]["top_income_only"]["taxable_at_or_above_line"]
        is None
    )


def test_breakdown_poverty_adds_up_to_the_headline_basis():
    """The region table's absolute BHC poverty columns add up to the national figures:
    the headline's fall in people in poverty and the households not reached."""
    n = 4 * len(analysis.REGIONS)
    i = np.arange(n)
    base = i % 3 == 0
    # Some households leave poverty and one enters it, so the change is a net one.
    reform = (base & (i % 2 == 0)) | (i == 1)
    recipient = i % 4 < 2
    frame = pd.DataFrame(
        {
            "region": np.repeat(analysis.REGIONS, 4),
            "household_type": "Couple, no children",
            "weight": 1.0 + (i % 5) / 4,
            "n_people": 1 + i % 3,
            "n_children": i % 2,
            "n_wa_adults": 1,
            "n_sp_age": (i + 1) % 2,
            "eligible": recipient,
            "passported": recipient & (i % 8 == 0),
            "income_route": recipient,
            "recipient": recipient,
            "discount": np.where(recipient, 175.0, 0.0),
            "gain": np.where(recipient, 175.0, 0.0),
            "net_bhc_base": 20_000.0,
            "bill": 1_500.0,
            "assessed_income": 30_000.0,
            "tested_income": 30_000.0,
            "top_earner_pensioner": False,
            "equivalisation_bhc": 1.0,
            "bottom4": base,
            "high_burden": False,
            "decile_bhc": 1 + i % 10,
            **{
                f"{m}_{s}": base if s == "base" else reform
                for m in ["abs_pov_bhc", "abs_pov_ahc", "rel_pov_bhc", "rel_pov_ahc"]
                for s in ["base", "reform"]
            },
        }
    )
    schedule = {
        "income_test": True,
        "bill_share": False,
        "thresholds": [0.0, 24_000.0, 24_000.0],
        "amounts": [175.0, 175.0, 0.0],
    }
    # One record per household: a region where 1-9 records cross shows no change.
    sparse = analysis.breakdown(Run("test", 2026, {}, frame, schedule), "region", frame)
    assert sparse.people_out_of_abs_bhc_poverty_k.isna().any()
    # Ten records per household, so no region's change rests on fewer than 10.
    frame = split_records(frame, 10)
    run = Run("test", 2026, {}, frame, schedule)
    rows = analysis.breakdown(run, "region", frame)
    people = next(
        p
        for p in analysis.poverty(run, frame)
        if p["measure"] == "abs_pov_bhc" and p["group"] == "people"
    )
    assert rows.people_out_of_abs_bhc_poverty_k.sum() == pytest.approx(
        -people["change_k"]
    )
    missed = next(
        c for c in analysis.coverage(run, frame) if c["group"] == "absolute BHC poverty"
    )
    assert rows.abs_bhc_poverty_not_reached_k.sum() / 1e3 == pytest.approx(
        missed["missed_m"]
    )
    reached = (rows.abs_bhc_poverty_reached * rows.abs_bhc_poverty_rate) @ (
        rows.households_m
    )
    assert reached / (rows.abs_bhc_poverty_rate @ rows.households_m) == pytest.approx(
        missed["covered"]
    )


def test_round_to_significant_figures():
    from uk_energy_reforms.dashboard_data import _round

    assert _round(
        {"a": 0.123456, "b": 123_456.7, "c": float("nan"), "d": 3, "e": [0.0]}
    ) == {"a": 0.1235, "b": 123_500.0, "c": None, "d": 3, "e": [0.0]}


def take_up_frame():
    """Four households: one passported and two through the income test leave absolute
    BHC poverty or receive the discount; one does neither."""
    crossed = np.array([True, True, False, False])
    in_poverty = np.array([True, True, True, False])
    frame = pd.DataFrame(
        {
            "weight": [2.0, 1.0, 3.0, 1.0],
            "n_people": [2, 1, 3, 2],
            "n_children": [1, 0, 1, 0],
            "n_wa_adults": [1, 1, 2, 1],
            "n_sp_age": [0, 0, 0, 1],
            "passported": [True, False, False, False],
            "recipient": [True, True, True, False],
            "discount": [175.0, 175.0, 175.0, 0.0],
            "abs_pov_bhc_base": in_poverty,
            "abs_pov_bhc_reform": in_poverty & ~crossed,
            **{
                f"{m}_{s}": in_poverty
                for m in ["abs_pov_ahc", "rel_pov_bhc", "rel_pov_ahc"]
                for s in ["base", "reform"]
            },
        }
    )
    return Run("test", 2026, {}, frame), frame


def split_records(frame, n=5):
    """The same households as ``n`` survey records each, at a ``1/n`` of the weight."""
    split = frame.loc[frame.index.repeat(n)].reset_index(drop=True)
    split["weight"] = split.weight / n
    return split


def test_poverty_records_who_crosses_the_line():
    run, frame = take_up_frame()
    # As five records each, ten records cross.
    rows = {
        (p["measure"], p["group"]): p
        for p in analysis.poverty(run, split_records(frame))
    }
    people = rows[("abs_pov_bhc", "people")]
    # Two households cross: 2 x 2 people (passported) and 1 x 1 person (income test).
    assert people["change_k"] == pytest.approx(-5 / 1e3)
    assert people["change_k_income_only"] == pytest.approx(-1 / 1e3)
    assert people["moved_records"] == 10 and not people["suppressed"]
    # People weights of 0.8 (five records) and 0.2 (five records).
    assert people["moved_ess"] == pytest.approx(25 / 3.4)
    # Only the passported household has a child: five records cross.
    children = rows[("abs_pov_bhc", "children")]
    assert children["suppressed"] and children["change_k"] is None
    assert children["baseline_rate"] == pytest.approx(1.0)
    assert rows[("rel_pov_ahc", "people")]["moved_records"] == 0


def test_changes_resting_on_fewer_than_ten_records_are_blanked():
    run, frame = take_up_frame()
    people = next(
        p
        for p in analysis.poverty(run, frame)
        if p["measure"] == "abs_pov_bhc" and p["group"] == "people"
    )
    # Two records cross: the change and its sample are left out, as for the income
    # measures' cells; the baseline rate stays.
    assert people["suppressed"]
    assert all(people[k] is None for k in analysis.POVERTY_SUPPRESSED)
    assert people["baseline_rate"] == pytest.approx(14 / 16)
    half = analysis.take_up_sensitivity(run, frame)[0]
    assert half["abs_pov_bhc_change_k"] is None


def test_take_up_scales_households_eligible_through_the_income_test():
    run, frame = take_up_frame()
    frame = split_records(frame)
    half, three_quarters = analysis.take_up_sensitivity(run, frame)
    assert half["take_up"] == 0.5 and three_quarters["take_up"] == 0.75
    # Passported: 2 households x £175. Income test: 4 households x £175, half claim.
    assert half["cost_bn"] == pytest.approx((350 + 0.5 * 700) / 1e9)
    assert half["recipients_m"] == pytest.approx((2 + 0.5 * 4) / 1e6)
    assert half["recipient_share"] == pytest.approx(4 / 7)
    assert half["abs_pov_bhc_change_k"] == pytest.approx((-5 + 0.5 * 1) / 1e3)
    assert three_quarters["rel_pov_ahc_change_k"] == 0
    partial = Run("test", 2026, {}, frame, take_up=0.5)
    assert analysis.take_up_sensitivity(partial, frame) == []


@pytest.mark.parametrize(
    "year, option, microcosm, efrs",
    [
        (2026, "rf_flat", "175 GBP", "175 GBP"),
        (2026, "rf_flat_bill_share", "13.14%", "15.38%"),
        (2026, "rf_flat_budget_2bn", "167.35 GBP", "152.55 GBP"),
        (2027, "rf_flat_budget_2bn", "171.19 GBP", "155.09 GBP"),
    ],
)
def test_flat_description(year, option, microcosm, efrs):
    import json
    from pathlib import Path

    from uk_energy_reforms.report import markdown

    root = Path(__file__).resolve().parents[1]
    folder = root / "analyses" / "rf-billing-me-softly" / f"results-{year}"
    results = json.loads((folder / "results.json").read_text())
    description = next(
        line
        for line in markdown(results, year).splitlines()
        if line.startswith(f"**{option}**: ")
    )
    assert "below 24,000 GBP or passported" in description
    if option == "rf_flat":
        assert "175 GBP per household" in description
    else:
        assert f"`microcosm_national`: {microcosm}" in description
        assert f"`efrs_1573`: {efrs}" in description
        assert "175 GBP" not in description
