import pytest

from quant.strategy2_settings import load_strategy2_portfolio_config


def write_config(path, body):
    path.write_text(body, encoding="utf-8")


def test_strategy2_settings_are_loaded_from_config_ini(tmp_path):
    path = tmp_path / "config.ini"
    write_config(
        path,
        """
[strategy2]
max_positions = 7
max_position_pct = 0.12
risk_per_trade = 0.008
reduced_entry_budget_multiplier = 0.40
""".strip(),
    )

    config = load_strategy2_portfolio_config(path)

    assert config.max_positions == 7
    assert config.max_position_pct == pytest.approx(0.12)
    assert config.risk_per_trade == pytest.approx(0.008)
    assert config.reduced_entry_budget_multiplier == pytest.approx(0.40)


def test_strategy2_settings_reject_a_missing_required_value(tmp_path):
    path = tmp_path / "config.ini"
    write_config(
        path,
        """
[strategy2]
max_positions = 10
max_position_pct = 0.15
risk_per_trade = 0.01
""".strip(),
    )

    with pytest.raises(ValueError, match="reduced_entry_budget_multiplier"):
        load_strategy2_portfolio_config(path)


def test_strategy2_settings_reuse_backtest_range_validation(tmp_path):
    path = tmp_path / "config.ini"
    write_config(
        path,
        """
[strategy2]
max_positions = 0
max_position_pct = 1.50
risk_per_trade = 0.01
reduced_entry_budget_multiplier = 0.50
""".strip(),
    )

    with pytest.raises(ValueError, match="max_positions"):
        load_strategy2_portfolio_config(path)
